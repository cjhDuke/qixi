"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(name) {
    this.name = name;
    this.value = "";
    this.checked = false;
    this.hidden = false;
    this.disabled = false;
    this.textContent = "";
    this.listeners = {};
  }
  addEventListener(type, handler) { this.listeners[type] = handler; }
  async fire(type, extra = {}) {
    return this.listeners[type]?.({ currentTarget: this, target: this, preventDefault() {}, ...extra });
  }
  click() { this.lastClick = this.fire("click"); }
}

function fixture(api) {
  const names = ["compute-dialog", "compute-form", "compute-open", "training-room-compute", "compute-cancel",
    "compute-connect", "compute-apply-direct", "compute-local", "compute-check-result", "compute-error",
    "compute-fingerprint", "compute-key-title", "compute-old-key", "compute-fingerprint-value", "compute-setup", "compute-download-hint",
    "compute-install-status", "compute-prepare-all", "compute-recheck"];
  const nodes = Object.fromEntries(names.map(name => [name, new Element(name)]));
  const roles = ["role-play", "role-training", "role-contribution"];
  const fields = Object.fromEntries(["command", "password", ...roles].map(name => [name, new Element(name)]));
  for (const name of roles) fields[name].checked = true;
  nodes["compute-form"].elements = { namedItem: name => fields[name] };
  nodes["compute-dialog"].showModal = function () { this.open = true; };
  nodes["compute-dialog"].close = function () { this.open = false; this.listeners.close?.(); };
  let applied;
  let nextTimer = 0;
  let nextUuid = 0;
  const timers = new Map();
  const state = { remoteCompute: { play: "", training: "", contribution: "" }, remoteComputeType: {}, busy: false };
  const source = fs.readFileSync(path.join(__dirname, "../app/ui/desk.js"), "utf8");
  const begin = source.indexOf('const computeDialog = byId("compute-dialog")');
  const end = source.indexOf("\nconst actions =", begin);
  assert.ok(begin >= 0 && end > begin);
  const context = vm.createContext({
    window: { confirm: () => true }, byId: id => nodes[id], state, pending: false, session: "test-session", requestVersion: 0,
    updateText: (node, value) => { node.textContent = String(value); }, api,
    applyState: value => { applied = value; }, render() {}, setTimeout: fn => fn(),
    setInterval: fn => { const id = ++nextTimer; timers.set(id, fn); return id; },
    clearInterval: id => timers.delete(id),
    crypto: { randomUUID: () => (++nextUuid).toString(16).padStart(32, "0") },
  });
  vm.runInContext(source.slice(begin, end), context);
  return { nodes, fields, state, context, getApplied: () => applied,
    tickProgress: () => [...timers.values()].at(-1)?.() };
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

const all = { analysis: true, gomoku: true, training: true, contribution: true };
function connected(sessionId, host, checked = all) {
  return { sessionId, host, capabilities: { autoDL: true, checked, ...checked, python: "3.12", cuda: true, gpuVisible: true,
    requirements: { python: true, analysisEngine: true, goModel: true,
      contributionVersion: "v1.18.2", contributionEngine: true, torch: true, torchRun: true, memfd: true } } };
}

test("连接时显示后台进度，关闭窗口会取消该连接", async () => {
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  const requests = [];
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return pending;
    if (endpoint === "/api/compute-connect-progress") return { message: "正在发送远程组件：50%" };
    if (endpoint === "/api/compute-connect-cancel") return { ok: true };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  const running = f.nodes["compute-connect"].fire("click");
  await f.tickProgress();
  assert.match(f.nodes["compute-check-result"].textContent, /50%/);
  f.nodes["compute-dialog"].close();
  resolve({ sessionId: "late", host: "u@host:22", capabilities: {} });
  await running;
  const connect = requests.find(item => item.endpoint === "/api/compute-connect");
  const cancel = requests.find(item => item.endpoint === "/api/compute-connect-cancel");
  assert.equal(cancel.body.progressId, connect.body.progressId);
  assert.equal(f.fields.password.value, "");
});

test("连接中修改命令可重新连接，旧响应不能解锁或覆盖新连接", async () => {
  const first = deferred(), second = deferred(), requests = [];
  let count = 0;
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return ++count === 1 ? first.promise : second.promise;
    if (endpoint === "/api/compute-connect-cancel") return { ok: true };
    if (endpoint === "/api/compute-connect-progress") return { message: "第二次连接中" };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@first";
  f.fields.password.value = "test-password";
  const old = f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-connect"].disabled, true);
  f.fields.command.value = "ssh u@second";
  await f.nodes["compute-form"].fire("input", { target: f.fields.command });
  assert.equal(f.nodes["compute-connect"].disabled, false);
  const current = f.nodes["compute-connect"].fire("click");
  first.resolve(connected("old", "u@first:22"));
  await old;
  assert.equal(f.nodes["compute-connect"].disabled, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  await f.tickProgress();
  assert.equal(f.nodes["compute-check-result"].textContent, "第二次连接中");
  second.resolve(connected("new", "u@second:22"));
  await current;
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /u@second:22/);
  const connect = requests.filter(item => item.endpoint === "/api/compute-connect");
  const cancel = requests.find(item => item.endpoint === "/api/compute-connect-cancel");
  assert.equal(cancel.body.progressId, connect[0].body.progressId);
  assert.notEqual(connect[0].body.progressId, connect[1].body.progressId);
});

test("安装中修改密码重置控件，旧安装结果不能覆盖或解锁新连接", async () => {
  const installation = deferred(), second = deferred();
  let connections = 0;
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return ++connections === 1
      ? missing("gomoku") : second.promise;
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return installation.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@first";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  const old = f.nodes["compute-prepare-all"].fire("click");
  await Promise.resolve();
  assert.equal(f.nodes["compute-connect"].disabled, true);
  f.fields.password.value = "new-password";
  await f.nodes["compute-form"].fire("input", { target: f.fields.password });
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.equal(f.nodes["compute-prepare-all"].disabled, false);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  const current = f.nodes["compute-connect"].fire("click");
  installation.resolve({ state: "finished", message: "完成", result: connected("installed", "u@first:22") });
  await old;
  assert.equal(f.nodes["compute-connect"].disabled, true);
  second.resolve(connected("new", "u@second:22"));
  await current;
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /u@second:22/);
});

test("重检中修改命令，旧结果不会使新的连接提前解锁", async () => {
  const refresh = deferred(), second = deferred();
  let connections = 0;
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return ++connections === 1
      ? connected("old", "u@first:22") : second.promise;
    if (endpoint === "/api/compute-refresh") return refresh.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@first";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  const old = f.nodes["compute-recheck"].fire("click");
  f.fields.command.value = "ssh u@second";
  await f.nodes["compute-form"].fire("input", { target: f.fields.command });
  assert.equal(f.nodes["compute-connect"].disabled, false);
  f.fields.password.value = "test-password";
  const current = f.nodes["compute-connect"].fire("click");
  refresh.resolve(connected("refreshed", "u@first:22"));
  await old;
  assert.equal(f.nodes["compute-connect"].disabled, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  second.resolve(connected("new", "u@second:22"));
  await current;
  assert.match(f.nodes["compute-check-result"].textContent, /u@second:22/);
});

test("重新检查返回 Python 仍缺失时，不能应用这台主机", async () => {
  const noPython = { autoDL: true, checked: all, python: "", analysis: false, gomoku: false, training: false,
    contribution: false, cuda: false, requirements: { python: false } };
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return connected("prepared", "u@host:22");
    if (endpoint === "/api/compute-refresh") return { sessionId: "refreshed", host: "u@host:22", capabilities: noPython };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-recheck"].fire("click");
  assert.equal(f.nodes["compute-prepare-all"].hidden, false);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.equal(f.nodes["compute-connect"].disabled, false);
});

test("重新连接前清除旧会话和安装区，失败后不能恢复或安装旧会话", async () => {
  const retry = deferred(), requests = [];
  let attempts = 0;
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body });
    if (endpoint === "/api/compute-connect") return ++attempts === 1
      ? connected("old", "u@host:22") : retry.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup"].hidden, false);
  f.fields.password.value = "test-password";
  const running = f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  f.fields["role-training"].checked = false;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-training"] });
  assert.equal(f.nodes["compute-setup"].hidden, true);
  retry.resolve(Promise.reject(new Error("SSH 登录失败")));
  await running;
  assert.equal(f.nodes["compute-error"].textContent, "SSH 登录失败");
  assert.equal(f.nodes["compute-setup"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  await f.nodes["compute-prepare-all"].fire("click");
  assert.equal(requests.filter(item => item.endpoint === "/api/compute-install").length, 0);
});

test("主机指纹变化后取消不会重连，确认才提交新旧指纹", async () => {
  const requests = [];
  const f = fixture(async (endpoint, body) => {
    requests.push(body);
    const error = new Error("指纹变化");
    error.details = { fingerprint: "new", previousFingerprint: "old" };
    throw error;
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test";
  const connect = () => f.nodes["compute-connect"].fire("click");
  await connect();
  assert.match(f.nodes["compute-old-key"].textContent, /old/);
  assert.match(f.nodes["compute-fingerprint-value"].textContent, /new/);
  f.context.window.confirm = () => false;
  await connect();
  assert.equal(requests.length, 1);
  f.context.window.confirm = () => true;
  await connect();
  assert.equal(requests[1].previousFingerprint, "old");
  assert.equal(requests[1].fingerprint, "new");
});

test("关闭窗口后忽略迟到的连接结果并清除密码", async () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  const f = fixture(() => promise);
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "temporary-password";
  const running = f.nodes["compute-connect"].fire("click");
  f.nodes["compute-dialog"].close();
  resolve({ sessionId: "late", host: "u@host:22", capabilities: {} });
  await running;
  assert.equal(f.fields.password.value, "");
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.equal(f.getApplied(), undefined);
});

test("在 SSH 密码框按回车连接，不会误应用空别名", async () => {
  const requests = [];
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body });
    return { sessionId: "prepared", host: "u@host:22", capabilities: {} };
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "temporary-password";
  let prevented = false;
  await f.nodes["compute-form"].fire("keydown", { key: "Enter", target: f.fields.password,
    preventDefault() { prevented = true; } });
  await f.nodes["compute-connect"].lastClick;
  assert.equal(prevented, true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].endpoint, "/api/compute-connect");
});

function missing(component) {
  const result = connected("prepared", "u@host:22");
  const caps = result.capabilities;
  if (component === "python") {
    caps.requirements = { python: false };
    caps.python = "";
    caps.analysis = caps.contribution = false;
  } else {
    caps.requirements.torch = caps.requirements.torchRun = false;
  }
  caps.gomoku = caps.training = caps.cuda = false;
  return result;
}

async function connect(f) {
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
}

test("只展示指定镜像、任务和依赖补齐入口", () => {
  const html = fs.readFileSync(path.join(__dirname, "../app/ui/index.html"), "utf8").split("</dialog>")[0];
  assert.ok(html.includes('href="https://www.autodl.art/i/lightvector/KataGo/1.18.2"'));
  assert.match(html, /有卡模式/);
  assert.doesNotMatch(html, /SSH 别名|OpenCL|ROCm|analysis-backend|torch-backend|下载其他版本/);
});

test("首次核对指纹后清空密码，显示镜像版本和实际检查结果", async () => {
  const f = fixture(async (endpoint, body) => {
    assert.equal(endpoint, "/api/compute-connect");
    if (!body.fingerprint) throw Object.assign(new Error("核对"), { details: { fingerprint: "key" } });
    assert.equal(body.fingerprint, "key");
    assert.equal(body.password, "test-password");
    const result = connected("prepared", "u@host:22");
    result.capabilities.details = { analysis: "KataGo v1.18.2，建议 16 个搜索线程。" };
    return result;
  });
  await connect(f);
  assert.equal(f.nodes["compute-fingerprint"].hidden, false);
  assert.equal(f.nodes["compute-fingerprint-value"].textContent, "key");
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.fields.password.value, "");
  assert.match(f.nodes["compute-check-result"].textContent, /16 个搜索线程/);
  assert.match(f.nodes["compute-check-result"].textContent, /v1.18.2 \/ CUDA/);
  assert.equal(f.nodes["compute-prepare-all"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

for (let mask = 0; mask < 8; mask++) {
  test("任务组合只检查并应用勾选项 " + mask, async () => {
    const requests = [];
    const f = fixture(async (endpoint, body) => {
      requests.push([endpoint, JSON.parse(JSON.stringify(body))]);
      return connected("prepared", "u@host:22", body.checks);
    });
    const roles = { play: !!(mask & 1), training: !!(mask & 2), contribution: !!(mask & 4) };
    for (const key of Object.keys(roles)) f.fields["role-" + key].checked = roles[key];
    await connect(f);
    if (!mask) {
      assert.equal(requests.length, 0);
      assert.equal(f.nodes["compute-apply-direct"].disabled, true);
      return;
    }
    assert.deepEqual(requests[0][1].checks, { analysis: roles.play, gomoku: roles.play,
      training: roles.training, contribution: roles.contribution });
    assert.equal(f.nodes["compute-prepare-all"].hidden, true);
    await f.nodes["compute-apply-direct"].fire("click");
    assert.deepEqual(requests[1], ["/api/action", { action: "setRemotePasswordCompute",
      args: { sessionId: "prepared", roles } }]);
    assert.equal(f.nodes["compute-dialog"].open, false);
  });
}

test("变更任务自动重检并更新会话，切回本机清空三个任务", async () => {
  const calls = [];
  const f = fixture(async (endpoint, body) => {
    calls.push([endpoint, JSON.parse(JSON.stringify(body))]);
    return connected("new", "u@host:22", body.checks);
  });
  await connect(f);
  f.fields["role-play"].checked = false;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-play"] });
  assert.deepEqual(calls[1], ["/api/compute-refresh", { sessionId: "new",
    checks: { ...all, analysis: false, gomoku: false } }]);
  await f.nodes["compute-local"].fire("click");
  assert.deepEqual(calls[2][1].args, { play: "", training: "", contribution: "" });
});

for (const key of ["analysis", "contribution", "autoDL", "checked", "gpuVisible"]) {
  test("缺少 " + key + " 不可应用，也不下载其他引擎", async () => {
    const result = connected("prepared", "u@host:22");
    result.capabilities[key] = false;
    if (key === "gpuVisible") result.capabilities.gomoku = result.capabilities.cuda = false;
    const f = fixture(async endpoint => {
      assert.equal(endpoint, "/api/compute-connect");
      return result;
    });
    await connect(f);
    assert.equal(f.nodes["compute-apply-direct"].disabled, true);
    assert.equal(f.nodes["compute-prepare-all"].hidden, true);
  });
}

for (const first of ["python", "gomoku"]) {
  test("按需补齐并逐次重检 " + first, async () => {
    const jobs = [];
    const f = fixture(async (endpoint, body) => {
      if (endpoint === "/api/compute-connect") return missing(first);
      if (endpoint === "/api/compute-install") {
        jobs.push([body.component, body.variant, body.sessionId]);
        return { jobId: body.component };
      }
      assert.equal(endpoint, "/api/compute-install-status");
      const result = body.jobId === "python" ? missing("gomoku") : connected("done", "u@host:22");
      result.sessionId = "after-" + body.jobId;
      return { state: "finished", result, message: "完成" };
    });
    await connect(f);
    assert.equal(jobs.length, 0);
    assert.equal(f.nodes["compute-prepare-all"].hidden, false);
    assert.equal(f.nodes["compute-apply-direct"].disabled, true);
    await f.nodes["compute-prepare-all"].fire("click");
    assert.deepEqual(jobs, first === "python" ? [["python", "", "prepared"], ["gomoku", "cu130", "after-python"]]
      : [["gomoku", "cu130", "prepared"]]);
    assert.equal(f.nodes["compute-apply-direct"].disabled, false);
    assert.equal(f.nodes["compute-prepare-all"].hidden, true);
  });
  test("安装失败用新会话重试，仍缺失时停止 " + first, async () => {
    const sessions = [];
    const f = fixture(async (endpoint, body) => {
      if (endpoint === "/api/compute-connect") return missing(first);
      if (endpoint === "/api/compute-install") {
        sessions.push(body.sessionId);
        return { jobId: "job" };
      }
      return sessions.length === 1 ? { state: "failed", message: "网络异常", result: { sessionId: "retry" } }
        : { state: "finished", result: missing(first) };
    });
    await connect(f);
    await f.nodes["compute-prepare-all"].fire("click");
    assert.match(f.nodes["compute-error"].textContent, /网络异常/);
    await f.nodes["compute-prepare-all"].fire("click");
    assert.deepEqual(sessions, ["prepared", "retry"]);
    assert.match(f.nodes["compute-error"].textContent, /仍未通过/);
    assert.equal(f.nodes["compute-apply-direct"].disabled, true);
    assert.equal(f.nodes["compute-connect"].disabled, false);
  });
}

test("重检失败不能沿用旧结果，恢复后方可应用", async () => {
  let count = 0;
  const f = fixture(async () => {
    if (++count === 2) throw new Error("网络中断");
    return connected("prepared", "u@host:22");
  });
  await connect(f);
  await f.nodes["compute-recheck"].fire("click");
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  await f.nodes["compute-recheck"].fire("click");
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

for (const fault of ["torch", "torchRun", "cuda"]) {
  test("可见显卡且缺少 " + fault + " 时提示补齐依赖", async () => {
    const result = connected("prepared", "u@host:22");
    const status = result.capabilities;
    status.training = false;
    if (fault === "cuda") status.cuda = false;
    else status.requirements[fault] = false;
    const f = fixture(async () => result);
    await connect(f);
    assert.equal(f.nodes["compute-prepare-all"].hidden, false);
    assert.equal(f.nodes["compute-apply-direct"].disabled, true);
    assert.match(f.nodes["compute-download-hint"].textContent, /CUDA 13/);
  });
}

test("镜像贡献需要单独补齐官方 CUDA 引擎，重检后展示真实构建", async () => {
  const jobs = [];
  const f = fixture(async (endpoint, body) => {
    const result = connected("prepared", "u@host:22");
    if (endpoint === "/api/compute-connect") {
      result.capabilities.contribution = false;
      result.capabilities.requirements.contributionInstalled = false;
      return result;
    }
    if (endpoint === "/api/compute-install") {
      jobs.push([body.component, body.variant]);
      return { jobId: "job" };
    }
    assert.equal(endpoint, "/api/compute-install-status");
    result.capabilities.requirements.contributionRevision = "fd0723fdbc0e9d82";
    return { state: "finished", result, message: "完成" };
  });
  await connect(f);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.equal(f.nodes["compute-prepare-all"].hidden, false);
  assert.match(f.nodes["compute-download-hint"].textContent, /官方 KataGo 贡献引擎/);
  assert.deepEqual(jobs, []);
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(jobs, [["contribution", "cuda132"]]);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /fd0723fdbc0e/);
});
