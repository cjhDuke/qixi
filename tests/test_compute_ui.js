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
  const names = ["compute-dialog", "compute-form", "compute-open", "training-room-compute", "compute-cancel", "compute-check",
    "compute-connect", "compute-apply-direct", "compute-local", "compute-check-result", "compute-error",
    "compute-fingerprint", "compute-key-title", "compute-old-key", "compute-fingerprint-value", "compute-play-games", "compute-play-note", "compute-setup", "compute-setup-python",
    "compute-setup-analysis", "compute-setup-model", "compute-setup-contribution", "compute-setup-gomoku", "compute-setup-note",
    "compute-install-python", "compute-install-analysis", "compute-install-model", "compute-install-contribution", "compute-install-gomoku",
    "compute-install-status", "compute-prepare-all", "compute-recheck", "submit"];
  const nodes = Object.fromEntries(names.map(name => [name, new Element(name)]));
  const fields = Object.fromEntries(["command", "password", "play", "training", "contribution",
    "role-play", "role-training", "role-contribution", "check-analysis", "check-gomoku", "analysis-backend", "katago-backend", "torch-backend"].map(name => [name, new Element(name)]));
  fields["analysis-backend"].value = "auto";
  fields["katago-backend"].value = "opencl";
  fields["torch-backend"].value = "cpu";
  for (const name of ["role-play", "role-training", "role-contribution", "check-analysis", "check-gomoku"]) fields[name].checked = true;
  nodes["compute-form"].elements = { namedItem: name => fields[name] };
  nodes["compute-form"].querySelector = () => nodes.submit;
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

function connected(sessionId, host) {
  return { sessionId, host, capabilities: { python: "3.12", analysis: true, gomoku: true,
    training: true, contribution: true, cuda: true,
    requirements: { python: true, analysisEngine: true, goModel: true,
      contributionEngine: true, torch: true, memfd: true } } };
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
  assert.equal(f.nodes["compute-check"].disabled, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  await f.tickProgress();
  assert.equal(f.nodes["compute-check-result"].textContent, "第二次连接中");
  second.resolve(connected("new", "u@second:22"));
  await current;
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.equal(f.nodes["compute-check"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /u@second:22/);
  const connect = requests.filter(item => item.endpoint === "/api/compute-connect");
  const cancel = requests.find(item => item.endpoint === "/api/compute-connect-cancel");
  assert.equal(cancel.body.progressId, connect[0].body.progressId);
  assert.notEqual(connect[0].body.progressId, connect[1].body.progressId);
});

test("连接中编辑别名不会使当前连接失效或提前解锁按钮", async () => {
  const pending = deferred();
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return pending.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  const running = f.nodes["compute-connect"].fire("click");
  f.fields.play.value = "separate-alias";
  await f.nodes["compute-form"].fire("input", { target: f.fields.play });
  assert.equal(f.nodes["compute-connect"].disabled, true);
  assert.equal(f.nodes["compute-check"].disabled, true);
  pending.resolve(connected("prepared", "u@host:22"));
  await running;
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /u@host:22/);
});

test("修改别名可重试，旧别名检查响应不能解锁新检查", async () => {
  const first = deferred(), second = deferred();
  let count = 0;
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-check") return ++count === 1 ? first.promise : second.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.play.value = "first";
  const old = f.nodes["compute-check"].fire("click");
  f.fields.play.value = "second";
  await f.nodes["compute-form"].fire("input", { target: f.fields.play });
  assert.equal(f.nodes["compute-check"].disabled, false);
  const current = f.nodes["compute-check"].fire("click");
  first.resolve({ analysis: true, cuda: true });
  await old;
  assert.equal(f.nodes["compute-check"].disabled, true);
  assert.doesNotMatch(f.nodes["compute-check-result"].textContent, /first/);
  second.resolve({ analysis: true, cuda: true });
  await current;
  assert.equal(f.nodes["compute-check"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /second/);
});

test("选择任务时使进行中的别名检查失效，保留直连结果", async () => {
  const check = deferred();
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return connected("prepared", "u@host:22");
    if (endpoint === "/api/compute-check") return check.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  f.fields.play.value = "some-alias";
  const running = f.nodes["compute-check"].fire("click");
  f.fields["role-training"].checked = false;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-training"] });
  assert.equal(f.nodes["compute-check"].disabled, false);
  check.resolve({ analysis: true, cuda: true });
  await running;
  assert.match(f.nodes["compute-check-result"].textContent, /u@host:22/);
  assert.doesNotMatch(f.nodes["compute-check-result"].textContent, /some-alias/);
});

test("安装期间修改别名不会中断安装检查或重置忙碌状态", async () => {
  const installation = deferred();
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return connected("prepared", "u@host:22");
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return installation.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  const running = f.nodes["compute-install-contribution"].fire("click");
  await Promise.resolve();
  f.fields.play.value = "other-alias";
  await f.nodes["compute-form"].fire("input", { target: f.fields.play });
  assert.equal(f.nodes["compute-connect"].disabled, true);
  assert.equal(f.nodes["compute-check"].disabled, true);
  installation.resolve({ state: "finished", message: "完成", result: connected("installed", "u@host:22") });
  await running;
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /u@host:22/);
});

test("安装中修改密码重置控件，旧安装结果不能覆盖或解锁新连接", async () => {
  const installation = deferred(), second = deferred();
  let connections = 0;
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return ++connections === 1
      ? connected("old", "u@first:22") : second.promise;
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return installation.promise;
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@first";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  const old = f.nodes["compute-install-contribution"].fire("click");
  await Promise.resolve();
  assert.equal(f.nodes["compute-connect"].disabled, true);
  f.fields.password.value = "new-password";
  await f.nodes["compute-form"].fire("input", { target: f.fields.password });
  assert.equal(f.nodes["compute-connect"].disabled, false);
  assert.equal(f.nodes["compute-install-contribution"].disabled, false);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  const current = f.nodes["compute-connect"].fire("click");
  installation.resolve({ state: "finished", message: "完成", result: connected("installed", "u@first:22") });
  await old;
  assert.equal(f.nodes["compute-connect"].disabled, true);
  assert.equal(f.nodes["compute-check"].disabled, true);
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

test("只选择官方贡献时不提示准备对局模型", async () => {
  const f = fixture(async () => ({ sessionId: "prepared", host: "u@host:22", capabilities: {
    python: "3.12", analysis: false, gomoku: false, training: false, contribution: false, cuda: false,
    requirements: { python: true, analysisEngine: false, goModel: false, contributionEngine: false, torch: false, memfd: true },
  } }));
  f.context.openCompute();
  f.fields["role-play"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup-contribution"].hidden, false);
  assert.equal(f.nodes["compute-setup-analysis"].hidden, true);
  assert.equal(f.nodes["compute-setup-model"].hidden, true);
  assert.equal(f.nodes["compute-setup-gomoku"].hidden, true);
  f.fields["role-play"].checked = true;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-play"] });
  assert.equal(f.nodes["compute-setup-model"].hidden, false);
});

test("匹配 CUDA 时自动选择对应的围棋分析包，而不是 OpenCL", async () => {
  const requests = [];
  const capabilities = {
    python: "3.12", analysis: false, gomoku: true, training: true, contribution: true,
    cuda: true, cudaVersion: "12.8", cudnnVersion: "9.8.0",
    requirements: { python: true, analysisEngine: false, goModel: true,
      contributionEngine: true, torch: true, memfd: true, analysisBackend: "cuda128" },
  };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return {
      state: "finished", message: "完成",
      result: { sessionId: "done", host: "u@host:22", capabilities: {
        ...capabilities, analysis: true,
        requirements: { ...capabilities.requirements, analysisEngine: true },
      } },
    };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup-analysis"].hidden, false);
  assert.equal(f.fields["analysis-backend"].value, "auto");
  await f.nodes["compute-install-analysis"].fire("click");
  const install = requests.find(item => item.endpoint === "/api/compute-install");
  assert.equal(install.body.component, "analysis");
  assert.equal(install.body.variant, "cuda128");
  assert.equal(f.nodes["compute-setup-analysis"].hidden, true);
});

test("无法确认 CUDA 分析包时自动选择不会误下载 OpenCL", async () => {
  const requests = [];
  const capabilities = {
    python: "3.12", analysis: false, gomoku: true, training: true, contribution: true,
    cuda: true, cudaVersion: "12.4", cudnnVersion: "9.1.0",
    requirements: { python: true, analysisEngine: false, goModel: true,
      contributionEngine: true, torch: true, memfd: true, analysisBackend: "" },
  };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup-analysis"].hidden, false);
  assert.match(f.nodes["compute-setup-note"].textContent, /未检测到可以自动准备的 GPU 后端/);
  await f.nodes["compute-install-analysis"].fire("click");
  assert.equal(requests.filter(item => item.endpoint === "/api/compute-install").length, 0);
  assert.match(f.nodes["compute-error"].textContent, /没有检测到可自动准备的围棋 GPU 后端/);
  assert.equal(f.nodes["compute-install-status"].textContent, "未开始下载。");
  assert.equal(f.nodes["compute-install-analysis"].disabled, false);
});

test("其他显卡仍可在明确选择 OpenCL 后安装分析引擎", async () => {
  const requests = [];
  const capabilities = {
    python: "3.12", analysis: false, gomoku: true, training: true, contribution: true,
    cuda: false, requirements: { python: true, analysisEngine: false, goModel: true,
      contributionEngine: true, torch: true, memfd: true, analysisBackend: "" },
  };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return {
      state: "finished", message: "完成",
      result: { sessionId: "done", host: "u@host:22", capabilities: {
        ...capabilities, analysis: true,
        requirements: { ...capabilities.requirements, analysisEngine: true },
      } },
    };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  f.fields["analysis-backend"].value = "opencl";
  await f.nodes["compute-install-analysis"].fire("click");
  const install = requests.find(item => item.endpoint === "/api/compute-install");
  assert.equal(install.body.component, "analysis");
  assert.equal(install.body.variant, "opencl");
});

test("只检查环境，点击缺失组件后才安装并更新结果", async () => {
  const requests = [];
  const status = { python: "3.12", analysis: true, gomoku: true, training: true, contribution: false,
    cuda: true, requirements: { python: true, analysisEngine: true, goModel: true,
      contributionEngine: false, torch: true, memfd: true } };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return { state: "finished", message: "完成",
      result: { sessionId: "installed", host: "u@host:22", capabilities: {
        ...status, contribution: true, requirements: { ...status.requirements, contributionEngine: true },
      } } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(requests.length, 1);
  assert.equal(f.nodes["compute-setup-contribution"].hidden, false);
  assert.equal(f.nodes["compute-setup-gomoku"].hidden, true);
  f.fields["katago-backend"].value = "rocm";
  await f.nodes["compute-install-contribution"].fire("click");
  assert.deepEqual(requests[1], { endpoint: "/api/compute-install", body: {
    sessionId: "prepared", component: "contribution", variant: "rocm",
  } });
  assert.equal(f.nodes["compute-setup-contribution"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /官方贡献：可用/);
});

test("没有 Python 时可以连接检查，必须先点击安装 Python", async () => {
  const requests = [];
  const f = fixture(async (endpoint, body) => {
    requests.push(endpoint);
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: {
      python: "", analysis: false, gomoku: false, training: false, contribution: false, cuda: false,
      requirements: { python: false },
    } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup-python"].hidden, false);
  assert.equal(f.nodes["compute-setup-contribution"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.deepEqual(requests, ["/api/compute-connect"]);
});

test("安装返回 Python 仍缺失时，不能应用这台主机", async () => {
  const noPython = { python: "", analysis: false, gomoku: false, training: false,
    contribution: false, cuda: false, requirements: { python: false } };
  const f = fixture(async endpoint => {
    if (endpoint === "/api/compute-connect") return connected("prepared", "u@host:22");
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return { state: "finished", message: "完成",
      result: { sessionId: "installed", host: "u@host:22", capabilities: noPython } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-install-contribution"].fire("click");
  assert.equal(f.nodes["compute-setup-python"].hidden, false);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.equal(f.nodes["compute-connect"].disabled, false);
});

test("重新检查返回 Python 仍缺失时，不能应用这台主机", async () => {
  const noPython = { python: "", analysis: false, gomoku: false, training: false,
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
  assert.equal(f.nodes["compute-setup-python"].hidden, false);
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
  await f.nodes["compute-install-contribution"].fire("click");
  assert.equal(requests.filter(item => item.endpoint === "/api/compute-install").length, 0);
});

test("模型缺失时可单独准备，失败后使用新会话重试", async () => {
  const requests = [];
  let attempts = 0;
  const capabilities = { python: "3.12", analysis: false, gomoku: true, training: true, contribution: true, cuda: true,
    requirements: { python: true, analysisEngine: true, goModel: false, contributionEngine: true, torch: true, memfd: true } };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    if (endpoint === "/api/compute-install") { attempts += 1; return { jobId: "job" }; }
    if (endpoint === "/api/compute-install-status" && attempts === 1) return {
      state: "failed", message: "网络失败", result: { sessionId: "retry-session" },
    };
    if (endpoint === "/api/compute-install-status") return { state: "finished", message: "完成", result: {
      sessionId: "done", host: "u@host:22", capabilities: { ...capabilities, analysis: true,
        requirements: { ...capabilities.requirements, goModel: true } },
    } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-only-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-setup-model"].hidden, false);
  await f.nodes["compute-install-model"].fire("click");
  assert.equal(f.nodes["compute-error"].textContent, "网络失败");
  assert.equal(f.nodes["compute-install-status"].textContent, "准备未完成，请查看下方提示。");
  await f.nodes["compute-install-model"].fire("click");
  const installs = requests.filter(item => item.endpoint === "/api/compute-install");
  assert.deepEqual(installs.map(item => item.body.sessionId), ["prepared", "retry-session"]);
  assert.equal(installs[1].body.component, "model");
  assert.equal(f.nodes["compute-setup-model"].hidden, true);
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

test("首次核对指纹后连接，清空密码并只应用所选任务", async () => {
  const requests = [];
  const key = "SHA256:" + "A".repeat(43);
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect" && !body.fingerprint) {
      const error = new Error("首次连接"); error.details = { fingerprint: key }; throw error;
    }
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: {
      python: "3.12", analysis: true, gomoku: true, training: true, contribution: false, cuda: true,
      details: { contribution: "需要官方 KataGo" },
    } };
    return { remoteCompute: { play: "u@host:22" } };
  });
  f.context.openCompute();
  f.fields.command.value = "ssh -p 22 u@host";
  f.fields.password.value = "not-a-real-password";
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-fingerprint"].hidden, false);
  assert.equal(f.nodes["compute-fingerprint-value"].textContent, key);
  assert.equal(f.fields.password.value, "not-a-real-password");
  await f.nodes["compute-connect"].fire("click");
  assert.equal(requests[1].body.fingerprint, key);
  assert.equal(f.fields.password.value, "");
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /官方贡献：需要官方 KataGo/);
  f.fields["role-training"].checked = false;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-training"] });
  assert.equal(f.nodes["compute-check-result"].hidden, false);
  await f.nodes["compute-apply-direct"].fire("click");
  assert.deepEqual(requests[2].body, { action: "setRemotePasswordCompute", args: { sessionId: "prepared",
    roles: { play: true, training: false, contribution: true } } });
  assert.equal(f.nodes["compute-dialog"].open, false);
  assert.equal(f.fields.password.value, "");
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

test("原有 SSH 别名配置仍可分别应用", async () => {
  const requests = [];
  const f = fixture(async (endpoint, body) => { requests.push(JSON.parse(JSON.stringify(body))); return {}; });
  f.state.remoteCompute = { play: "play-alias", training: "", contribution: "old-alias" };
  f.state.remoteComputeType = { play: "alias", training: "local", contribution: "alias" };
  f.context.openCompute();
  assert.equal(f.fields.play.value, "play-alias");
  f.fields.training.value = "training-alias";
  await f.nodes["compute-form"].fire("submit");
  assert.deepEqual(requests[0], { action: "setRemoteCompute", args: {
    play: "play-alias", training: "training-alias", contribution: "old-alias" } });
});


test("连接与勾选变更只检查选择的任务和棋种", async () => {
  const requests = [];
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect" || endpoint === "/api/compute-refresh") {
      return { sessionId: endpoint.endsWith("refresh") ? "refreshed" : "prepared", host: "u@host:22",
        capabilities: { python: "3.12", analysis: true, gomoku: true, training: true, contribution: true,
          cuda: true, checked: body.checks, requirements: { python: true, analysisEngine: true,
            goModel: true, contributionEngine: true, torch: true, torchRun: true, memfd: true } } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-analysis"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  assert.deepEqual(requests[0].body.checks, { analysis: false, gomoku: true, training: true, contribution: false });
  assert.equal(requests.filter(item => item.endpoint === "/api/compute-install").length, 0);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
  f.fields["role-training"].checked = false;
  await f.nodes["compute-form"].fire("input", { target: f.fields["role-training"] });
  assert.equal(requests[1].endpoint, "/api/compute-refresh");
  assert.deepEqual(requests[1].body.checks, { analysis: false, gomoku: true, training: false, contribution: false });
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

test("一键准备只安装所选任务缺失的组件并逐项复查", async () => {
  const requests = [];
  const checks = { analysis: false, gomoku: false, training: true, contribution: true };
  let status = { python: "3.12", analysis: false, gomoku: false, training: false, contribution: false,
    cuda: false, gpuVendor: "nvidia", checked: checks, details: {}, requirements: { python: true,
      analysisEngine: null, goModel: null, contributionEngine: false, torch: false, torchRun: null, memfd: true } };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
    if (endpoint === "/api/compute-install") return { jobId: body.component };
    if (endpoint === "/api/compute-install-status") {
      if (body.jobId === "contribution") status = { ...status, contribution: true,
        requirements: { ...status.requirements, contributionEngine: true } };
      if (body.jobId === "gomoku") status = { ...status, training: true, cuda: true,
        requirements: { ...status.requirements, torch: true, torchRun: true } };
      return { state: "finished", message: "完成", result: {
        sessionId: "after-" + body.jobId, host: "u@host:22", capabilities: status } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["role-play"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  assert.equal(f.nodes["compute-prepare-all"].hidden, false);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  await f.nodes["compute-prepare-all"].fire("click");
  const installs = requests.filter(item => item.endpoint === "/api/compute-install");
  assert.deepEqual(installs.map(item => [item.body.component, item.body.variant]),
    [["contribution", "cuda"], ["gomoku", "cuda"]]);
  assert.equal(installs[1].body.sessionId, "after-contribution");
  assert.equal(f.nodes["compute-prepare-all"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

test("一键准备遇到无法确认的分析后端时不会猜测下载", async () => {
  const requests = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  const f = fixture(async (endpoint, body) => {
    requests.push(endpoint);
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: {
      python: "3.12", analysis: false, gomoku: false, training: false, contribution: false,
      cuda: false, checked: checks, details: {}, requirements: { python: true, analysisEngine: false,
        goModel: true, analysisBackend: "", torch: null, contributionEngine: null } } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(requests, ["/api/compute-connect"]);
  assert.match(f.nodes["compute-error"].textContent, /没有检测到可自动准备的围棋 GPU 后端/);
  assert.equal(f.nodes["compute-install-status"].textContent, "未开始下载：没有可自动准备的围棋后端。");
  assert.equal(f.nodes["compute-prepare-all"].disabled, false);
});


test("分析后端未确认时仍可准备模型，不会下载未知引擎", async () => {
  const requests = [];
  const checks = { analysis: true, gomoku: true, training: true, contribution: true };
  const capabilities = { python: "3.12.3", analysis: false, gomoku: true, training: true,
    contribution: true, cuda: true, cudaVersion: "12.4", cudnnVersion: "9.1.0", checked: checks,
    requirements: { python: true, analysisEngine: false, goModel: false, analysisBackend: "",
      contributionEngine: true, torch: true, torchRun: true, memfd: true } };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    if (endpoint === "/api/compute-install") return { jobId: "model-job" };
    if (endpoint === "/api/compute-install-status") return { state: "finished", message: "完成",
      result: { sessionId: "after-model", host: "u@host:22", capabilities: { ...capabilities,
        requirements: { ...capabilities.requirements, goModel: true } } } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-prepare-all"].fire("click");
  const installs = requests.filter(item => item.endpoint === "/api/compute-install");
  assert.deepEqual(installs.map(item => item.body.component), ["model"]);
  assert.match(f.nodes["compute-install-status"].textContent, /其他可准备的缺失项已处理/);
  assert.match(f.nodes["compute-error"].textContent, /没有检测到可自动准备的围棋 GPU 后端/);
  assert.equal(f.nodes["compute-apply-direct"].disabled, true);
  assert.equal(f.nodes["compute-prepare-all"].disabled, false);
});


test("准备其他组件后如果检测到匹配后端，会继续安装围棋引擎", async () => {
  const installs = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  let status = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
    contribution: false, cuda: true, details: {}, requirements: { python: true, analysisEngine: false,
      goModel: false, analysisBackend: "", contributionEngine: null, torch: null, memfd: null } };
  const f = fixture(async (endpoint, body) => {
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
    if (endpoint === "/api/compute-install") { installs.push({ ...body }); return { jobId: body.component }; }
    if (endpoint === "/api/compute-install-status") {
      if (body.jobId === "model") status = { ...status, requirements: { ...status.requirements,
        goModel: true, analysisBackend: "cuda128" } };
      if (body.jobId === "analysis") status = { ...status, analysis: true,
        requirements: { ...status.requirements, analysisEngine: true } };
      return { state: "finished", message: "完成", result: {
        sessionId: "after-" + body.jobId, host: "u@host:22", capabilities: status } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(installs.map(item => [item.component, item.variant]), [["model", ""], ["analysis", "cuda128"]]);
  assert.equal(f.nodes["compute-install-status"].textContent, "所需安装项已处理，并已重新检查。");
  assert.equal(f.nodes["compute-error"].hidden, true);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

test("组件安装后仍然缺失时停止重试并清除进行中的提示", async () => {
  const requests = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  const capabilities = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
    contribution: false, cuda: false, details: {}, requirements: { python: true, analysisEngine: false,
      goModel: false, analysisBackend: "", contributionEngine: null, torch: null, memfd: null } };
  const f = fixture(async (endpoint, body) => {
    requests.push({ endpoint, body: JSON.parse(JSON.stringify(body)) });
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities };
    if (endpoint === "/api/compute-install") return { jobId: "job" };
    if (endpoint === "/api/compute-install-status") return { state: "finished", message: "完成",
      result: { sessionId: "after-model", host: "u@host:22", capabilities } };
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(requests.filter(item => item.endpoint === "/api/compute-install").map(item => item.body.component), ["model"]);
  assert.equal(f.nodes["compute-install-status"].textContent, "准备未完成，请查看下方提示。");
  assert.match(f.nodes["compute-error"].textContent, /仍未通过检查/);
});

test("选择对局时至少要准备一个棋种", async () => {
  const requests = [];
  const f = fixture(async endpoint => { requests.push(endpoint); throw new Error("unexpected endpoint"); });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-analysis"].checked = false;
  f.fields["check-gomoku"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  assert.deepEqual(requests, []);
  assert.match(f.nodes["compute-check-result"].textContent, /至少一种.*对局棋种/);
});


test("CUDA 版本不匹配时一键准备独立运行库、模型并验证围棋", async () => {
  const installs = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  let status = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
    contribution: false, cuda: true, details: {}, requirements: { python: true, analysisEngine: false,
      goModel: false, analysisBackend: "cuda121managed", analysisOpenclGpu: false, contributionEngine: null, torch: null } };
  const f = fixture(async (endpoint, body) => {
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
    if (endpoint === "/api/compute-install") { installs.push({ ...body }); return { jobId: body.component }; }
    if (endpoint === "/api/compute-install-status") {
      if (body.jobId === "analysis") status = { ...status, requirements: { ...status.requirements, analysisEngine: true } };
      if (body.jobId === "model") status = { ...status, analysis: true,
        requirements: { ...status.requirements, goModel: true, analysisRun: true } };
      return { state: "finished", message: "完成", result: { sessionId: "after-" + body.jobId, host: "u@host:22", capabilities: status } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  assert.match(f.nodes["compute-setup-note"].textContent, /独立运行库/);
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(installs.map(item => [item.component, item.variant]), [["analysis", "cuda121managed"], ["model", ""]]);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

test("CUDA 推理失败时只对检测到的 OpenCL GPU 自动重试", async () => {
  for (const hasOpencl of [true, false]) {
    const installs = [];
    const checks = { analysis: true, gomoku: false, training: false, contribution: false };
    let status = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
      contribution: false, cuda: true, details: {}, requirements: { python: true, analysisEngine: false,
        goModel: true, analysisBackend: "cuda121managed", analysisOpenclGpu: hasOpencl, contributionEngine: null, torch: null } };
    const f = fixture(async (endpoint, body) => {
      if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
      if (endpoint === "/api/compute-install") { installs.push(body.variant); return { jobId: body.variant }; }
      if (endpoint === "/api/compute-install-status") {
        const ok = body.jobId === "opencl";
        status = { ...status, analysis: ok,
          requirements: { ...status.requirements, analysisEngine: true, analysisRun: ok, analysisActiveBackend: body.jobId } };
        return { state: "finished", message: "完成", result: { sessionId: "after-" + body.jobId, host: "u@host:22", capabilities: status } };
      }
      throw new Error("unexpected endpoint");
    });
    f.context.openCompute();
    f.fields.command.value = "ssh u@host";
    f.fields.password.value = "test-password";
    f.fields["check-gomoku"].checked = false;
    f.fields["role-training"].checked = false;
    f.fields["role-contribution"].checked = false;
    await f.nodes["compute-connect"].fire("click");
    await f.nodes["compute-prepare-all"].fire("click");
    assert.deepEqual(installs, hasOpencl ? ["cuda121managed", "opencl"] : ["cuda121managed"]);
    assert.equal(f.nodes["compute-apply-direct"].disabled, !hasOpencl);
    if (hasOpencl) assert.match(f.nodes["compute-check-result"].textContent, /OpenCL，速度可能较慢/);
    else assert.match(f.nodes["compute-error"].textContent, /仍未通过检查/);
  }
});


test("独立 CUDA 运行库下载失败后可自动尝试已检测到的 OpenCL", async () => {
  const installs = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  const base = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
    contribution: false, cuda: true, details: {}, requirements: { python: true, analysisEngine: false,
      goModel: true, analysisBackend: "cuda121managed", analysisOpenclGpu: true, contributionEngine: null, torch: null } };
  const f = fixture(async (endpoint, body) => {
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: base };
    if (endpoint === "/api/compute-install") { installs.push({ ...body }); return { jobId: body.variant }; }
    if (endpoint === "/api/compute-install-status") {
      if (body.jobId === "cuda121managed") return { state: "failed", message: "下载失败", result: { sessionId: "retry" } };
      return { state: "finished", message: "完成", result: { sessionId: "done", host: "u@host:22", capabilities: {
        ...base, analysis: true, requirements: { ...base.requirements, analysisEngine: true, analysisRun: true, analysisActiveBackend: "opencl" } } } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(installs.map(item => [item.variant, item.sessionId]), [["cuda121managed", "prepared"], ["opencl", "retry"]]);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
  assert.match(f.nodes["compute-check-result"].textContent, /OpenCL，速度可能较慢/);
});


test("系统 CUDA 运行失败时自动尝试独立运行库", async () => {
  const installs = [];
  const checks = { analysis: true, gomoku: false, training: false, contribution: false };
  let status = { python: "3.12", checked: checks, analysis: false, gomoku: false, training: false,
    contribution: false, cuda: true, details: {}, requirements: { python: true, analysisEngine: false,
      goModel: true, analysisBackend: "cuda121", analysisManagedBackend: "cuda121managed", analysisOpenclGpu: false,
      contributionEngine: null, torch: null } };
  const f = fixture(async (endpoint, body) => {
    if (endpoint === "/api/compute-connect") return { sessionId: "prepared", host: "u@host:22", capabilities: status };
    if (endpoint === "/api/compute-install") { installs.push(body.variant); return { jobId: body.variant }; }
    if (endpoint === "/api/compute-install-status") {
      const ok = body.jobId === "cuda121managed";
      status = { ...status, analysis: ok,
        requirements: { ...status.requirements, analysisEngine: ok, analysisRun: ok ? true : null } };
      return { state: "finished", message: "完成", result: { sessionId: "after-" + body.jobId, host: "u@host:22", capabilities: status } };
    }
    throw new Error("unexpected endpoint");
  });
  f.context.openCompute();
  f.fields.command.value = "ssh u@host";
  f.fields.password.value = "test-password";
  f.fields["check-gomoku"].checked = false;
  f.fields["role-training"].checked = false;
  f.fields["role-contribution"].checked = false;
  await f.nodes["compute-connect"].fire("click");
  assert.match(f.nodes["compute-setup-note"].textContent, /询问是否下载约 1–1.4 GB/);
  await f.nodes["compute-prepare-all"].fire("click");
  assert.deepEqual(installs, ["cuda121", "cuda121managed"]);
  assert.equal(f.nodes["compute-apply-direct"].disabled, false);
});

test("未原生匹配时取消下载，单项和一键准备都不发送安装请求", async () => {
  for (const id of ["compute-install-analysis", "compute-prepare-all"]) {
    const calls = [];
    const f = fixture(async endpoint => {
      calls.push(endpoint);
      return { sessionId: "ready", capabilities: { python: "3.12", checked: {
        analysis: true, gomoku: true, training: true, contribution: true },
        requirements: { python: true, analysisEngine: false, goModel: false,
          analysisBackend: "cuda121managed", analysisOpenclGpu: true } } };
    });
    const prompts = [];
    f.context.window.confirm = message => { prompts.push(message); return false; };
    f.context.openCompute();
    f.fields.command.value = "ssh u@host";
    f.fields.password.value = "test";
    await f.nodes["compute-connect"].fire("click");
    assert.equal(prompts.length, 0);
    await f.nodes[id].fire("click");
    assert.equal(prompts.length, 1);
    assert.match(prompts[0], /CUDA 12.1.*cuDNN 8.9.7.*1.18 GB/);
    assert.deepEqual(calls, ["/api/compute-connect"]);
    assert.match(f.nodes["compute-install-status"].textContent, /已取消/);
    assert.equal(f.nodes[id].disabled, false);
  }
});
