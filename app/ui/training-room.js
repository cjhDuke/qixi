"use strict";

(function () {
  const finite = n => typeof n === "number" && Number.isFinite(n) && n >= 0;
  const count = n => finite(n) ? n.toLocaleString("zh-CN") : "—";
  const num = (n, digits = 2) => finite(n) ? n.toFixed(digits) : "—";
  const stage = (label, status, tone = "idle") => ({ label, status, tone });
  const deviceKind = value => {
    const kind = String(value || "").trim().toLowerCase();
    if (!kind) return "";
    if (kind === "cpu") return "CPU";
    if (kind === "cuda" || kind.startsWith("cuda:")) return "GPU · CUDA";
    if (kind === "mps") return "GPU · MPS";
    return kind.toUpperCase();
  };
  const computeLabel = (compute, device, location) => {
    const name = String(compute || "").trim();
    const remote = location === "remote" || Boolean(name && name !== "本机" && !name.startsWith("本机 "));
    const kind = deviceKind(device);
    if (!remote) {
      if (!kind) return "本机 · 设备未记录";
      return kind === "CPU" ? "本机 CPU" : "本机 " + kind;
    }
    const host = name && name !== "远程主机" ? name : "";
    if (!kind) return ["远程", host, "设备未记录"].filter(Boolean).join(" · ");
    if (kind === "CPU") return ["远程 CPU", host].filter(Boolean).join(" · ");
    return ["远程 " + kind.split(" · ")[0], host, kind.split(" · ").slice(1).join(" · ")]
      .filter(Boolean).join(" · ");
  };
  const inferenceLabel = value => ({
    "cuda-fp16-compile": "GPU · FP16 + 编译",
    "cuda-fp16-fused": "GPU · FP16 + BN 融合",
    "cuda-triton-graph": "GPU · Triton + CUDA Graph",
    "cuda-triton-bias-graph": "GPU · Triton 大批次融合 + CUDA Graph",
    "cuda-autocast": "GPU · FP16 autocast",
    "cpu-fp32": "CPU · float32",
    "cpu-fp32-fused": "CPU · FP32 + BN 融合",
    "mps-fp32": "MPS · float32",
  })[value] || (String(value || "").trim() || "—");
  const tabs = {
    go: [
      ["overview", "运行概览", "room-live-overview"],
      ["search", "自我对弈", "contribute-pane-search"],
      ["uploads", "数据管理", "contribute-pane-uploads"],
      ["compute", "算力监控", "room-compute-pane"],
      ["logs", "运行日志", "contribute-pane-logs"],
      ["history", "历史记录", "contribute-pane-history"],
    ],
    gomoku: [
      ["overview", "运行概览", "room-live-overview"],
      ["search", "自我对弈", "training-search"],
      ["searchDetail", "模型推理", "training-inference"],
      ["samples", "数据管理", "room-samples-pane"],
      ["update", "网络训练", "training-optimization"],
      ["evaluation", "模型评估", "room-evaluation-pane"],
      ["compute", "算力监控", "room-compute-pane"],
      ["history", "历史记录", "room-history-pane"],
    ],
  };

  function adaptGo(cloud, configured) {
    cloud = cloud || {};
    const games = cloud.boards || [];
    const active = ["starting", "running", "stopping"].includes(cloud.phase);
    const playing = active ? Math.max(0, (cloud.started || 0) - (cloud.completed || 0), games.filter(g => g.status === "live").length) : 0;
    const leadGame = games.find(g => g.status === "live" && g.winrates?.length) || games.find(g => g.winrates?.length);
    const perf = cloud.performance;
    const model = cloud.modelName || "";
    const samples = cloud.trainingRows > 0 ? cloud.trainingRows : null;
    const onDevice = active || cloud.execution ? (cloud.execution === "remote" ? "SSH 远程" : "本机") : null;
    return {
      session: { phase: cloud.phase, active, played: cloud.completed ?? null, open: playing, compute: onDevice },
      games, search: leadGame?.replay?.at(-1) || null, model: model || null, samples,
      capabilities: tabs.go,
      kpis: [["当前模型", model || "未报告"], ["已结束对局", count(cloud.completed)],
        ["已确认样本行数", count(samples)], ["神经网络评估 / 秒", num(perf?.nnEvalsPerSecond, 1)]],
      stages: [
        stage("领取任务 / 加载模型", cloud.started ? "已接收任务" : cloud.phase === "starting" ? "准备中" : "等待开始", cloud.phase === "starting" ? "active" : cloud.started ? "done" : "idle"),
        stage("自我对弈", playing ? playing + " 局进行中" : cloud.completed ? "已结束 " + cloud.completed + " 局" : "待开局", playing ? "active" : cloud.completed ? "done" : "idle"),
        stage("数据上传", cloud.uploaded ? cloud.uploaded + " 局已确认" : "等待官方回执", cloud.uploaded ? "done" : "idle"),
        stage("模型训练 / 更新", "官方服务器处理 · 客户端不可见", "external"),
      ],
      compute: [["本次执行位置", onDevice || "未启动"], ["下次计算位置", configured ? "SSH · " + configured : "本机"],
        ["落子 / 秒", num(perf?.movesPerSecond)], ["神经网络评估 / 秒", num(perf?.nnEvalsPerSecond, 1)]],
      trend: { title:"围棋自对弈走势", note:"最近有遥测的一局：落子前黑方估计胜率，不是棋力或训练损失。", label:"黑方估计胜率", points:leadGame?.winrates || [], percent:true },
    };
  }

  const continuousId = "gomoku-continuous-v1";
  const pct = v => finite(v) ? (100 * v).toFixed(1) + "%" : "—";
  function outcome(wdl) {
    if (!wdl) return "—";
    const [w, d, l] = [..."WDL"].map(c => wdl.split(c).length - 1);
    return w + " 胜 " + d + " 和 " + l + " 负 · " + pct((w + d / 2) / wdl.length);
  }

  function continuousView(s) {
    const rows = s.metrics || [], last = rows.at(-1), l = s.learning || {}, info = s.learner || {};
    const gate = rows.findLast(r => r.gateWdl);
    const active = ["running","stopping"].includes(s.phase);
    const preview = s.phase === "idle";
    const n = s.round || 1, rounds = s.rounds || 0;
    const champion = last?.champion || 0;
    const loss = row => row.policy + .5 * row.value;
    const device = info.device || s.localDevice;
    const quota = info.quota || {9:45,10:6,11:8,12:10,13:14,14:22,15:195};
    const total = Object.values(quota).reduce((a,b) => a+b,0);
    const contest = {gate:"对冠军",confirm:"对冠军加赛",baseline:"对起始模型",blind:"冠军盲测"}[l.contest];
    const progress = contest ? contest + " · " + l.results.length + " / " + l.totalGames + " 局" : "";
    const update = l.epoch ? "第 " + l.epoch + " 个 epoch · " + l.batch + " / " + l.batches + " 批" : "最多 10 个 epoch";
    const gatePlan = rounds < 5 ? "本次不足 5 轮，不触发晋级评测" : "每 5 轮评测，共 " + Math.floor(rounds / 5) + " 次";
    const games = (s.completedInRound || 0) + " / " + total + " 局";
    const steps = [
      ["openings","筛选开局","15 路候选 320 个，选 90 个"],
      ["selfplay","自我对弈",preview ? total + " 局 · 动态搜索" : games],
      ["samples","按整局划分样本","各尺寸约 10% 对局留作验证"],
      ["review","困难局面复搜","最多 128 个局面 · 每个 512 次"],
      ["mix","混合回放","历史、复搜和分支样本"],
      ["update","更新网络与 EMA",update],
      ["evaluate","换色评测",l.stage === "evaluate" && progress || gatePlan],
      ["save","保存断点","优化器、回放池、EMA 和冠军"],
      ...(rounds === 100 ? [["blind","最终盲测",l.stage === "blind" && progress || "第 100 轮 · 500 局"]] : []),
    ];
    const pos = l.stage === "complete" ? steps.length : steps.findIndex(([id]) => id === l.stage);
    const stages = steps.map(([id,label,text],i) => {
      if (!preview && id === "evaluate" && n % 5) return stage(label,"本轮跳过");
      if (!preview && id === "blind" && n < 100) return stage(label,"第 100 轮执行");
      if (i < pos) return stage(label,"已完成","done");
      if (i === pos && s.phase === "stopping") return stage(label,"停止中");
      if (i === pos && !active) return stage(label,s.phase === "failed" ? "失败" : "已停止");
      return stage(label,text,i === pos && active ? "active" : "idle");
    });
    const latestGate = gate ? "第 " + gate.round + " 轮 · " +
      (gate.rollback ? "回滚" : gate.champion === gate.round ? "晋级" : "未晋级") : "尚未评测";
    const execution = computeLabel("本机",device);
    const plan = preview ? [["计划轮数",rounds + " 轮"],["每轮自对弈",total + " 局"],
      ["15 路占比",pct(quota[15]/total)],["晋级评测",gatePlan]] :
      [["训练轮次", (active ? n : rows.length) + " / " + rounds],
       ["本轮自对弈",games],["完整轮次对局",count(s.games)],["最近晋级评测",latestGate],
       ["本轮黑胜 / 和 / 白胜",l.outcomes?.join(" / ") || "—"],["累计采集局面",count(s.samples)]];
    const evalRows = [["晋级安排",gatePlan],["最近结果",latestGate],
      ["对冠军",outcome(gate?.gateWdl)],["对起始模型",outcome(gate?.baselineWdl)]];
    if (gate && finite(gate.gateLow)) evalRows.push(["对冠军 · 95% 区间",pct(gate.gateLow)+" ～ "+pct(gate.gateHigh)],
      ["对起点 · 95% 区间",pct(gate.baselineLow)+" ～ "+pct(gate.baselineHigh)]);
    if (l.stage === "evaluate" || l.stage === "blind") {
      if (progress) evalRows.unshift(["比赛进度",progress],["本组战绩",outcome(l.results)]);
      if (l.contest === "baseline") evalRows.push(["本轮对冠军",outcome(l.gateResult?.wdl)]);
    }
    if (l.blindResult) evalRows.push(["冠军盲测",outcome(l.blindResult.wdl)]);
    return {
      session:{id:s.runId,phase:s.phase,active,compute:execution,device}, capabilities:tabs.gomoku,
      kpis:[["起始模型",s.seedName || "请选择 FCN 权重"],["起始 Elo",s.seedRating ?? "待评级"],
        ["EMA 候选",last ? "第 " + last.round + " 轮 · 待独立评级" : "尚未生成"],
        ["当前冠军",champion ? "第 " + champion + " 轮" : "起始模型"],
        ...plan,[preview ? "计划设备" : "计算设备",execution],
        ["对弈模型",preview ? "每 4 轮用冠军，其余用 EMA" : n%4 ? "EMA" : "冠军"],
        ["最近训练损失",last ? num(loss(last),4) : "—"],["对应验证损失",num(last?.validationLoss,4)]],
      stages, evalRows,
      quotaRows:Object.entries(quota).map(([size,target]) => [size+" 路", (l.gamesBySize?.[size] ?? 0)+" / "+target+" 局"]),
      sampleRows:[["训练集 · 主线",count(l.fit)],["验证集",count(l.validation)],["分支样本",count(l.side)],
        ["已复搜局面",count(l.reviewed)],["历史主线轮数",count(l.historyRounds)+" / 20"],
        ["历史主线池",count(l.historySize)],["混合后训练局面",count(l.train)],["本轮新增局面",l.fit == null ? "—" : count(l.fit+l.validation+l.side)]],
      compute:[["执行设备",execution],["更新精度","FP32"],["CPU 线程",count(info.cpuThreads)],
        ["搜索进程",count(l.searchActors)],["推理路径",inferenceLabel(l.inferenceBackend)],
        ["上轮耗时（保存前）",last?.seconds != null ? num(last.seconds,1)+" 秒" : "—"]],
      trend:{title:"验证最佳 epoch 的训练损失",label:"总损失",
        note:"策略损失 + 价值损失 × 0.5。每轮按验证损失最低的 epoch 取值，棋力由换色对局评估。",
        points:rows.map(r => [r.round,loss(r)])},
    };
  }

  function adaptGomoku(raw, configured) {
    if (raw?.profileId === continuousId) return continuousView(raw);
    const snap = raw || {};
    const learn = snap.learning, info = snap.learner, metrics = snap.metrics || [];
    const running = snap.phase === "running";
    const active = running || snap.phase === "stopping";
    const savedRound = info?.checkpointRound ?? metrics.findLast(row => row.accepted !== false)?.round ?? 0;
    const last = info?.latestBatch || metrics.at(-1);
    const lossOf = row => row.policy + (row.diagnostics?.valueWeight ?? info?.valueWeight ?? 1) * row.value;
    const labels = ["selfplay", "samples", "update", "save", "evaluate", "complete"];
    const step = learn?.stage === "transfer" ? labels.length : labels.indexOf(learn?.stage);
    const phaseStep = (i, label, detail, idle) => stage(label,
      step > i ? "已完成" : step === i && running ? detail : step === i && snap.phase === "stopping" ? "停止中" : idle,
      step > i ? "done" : step === i && running ? "active" : "idle");
    const architecture = info?.architecture;
    const origin = snap.seedName || (architecture ? "新网络 · " + architecture.width + " 通道" : null);
    const currentMetric = metrics[savedRound - 1];
    const completed = metrics.findLast(row => Number.isFinite(row.elo));
    const lastGame = completed?.selfPlay;
    const measured = metrics.filter(row => finite(row.diagnostics?.roundSeconds) && Number.isFinite(row.elo));
    const latest = completed?.diagnostics || {};
    const comparable = measured.filter(row => {
      const d = row.diagnostics;
      return d.inferenceBackend === (info?.inferenceBackend || latest.inferenceBackend)
        && d.searchActors === (info?.searchActors ?? latest.searchActors)
        && (d.updatePrecision || "fp32") === (info?.updatePrecision || latest.updatePrecision || "fp32")
        && Boolean(d.ratingGraphs) === Boolean(info?.ratingGraphs ?? latest.ratingGraphs)
        && Boolean(row.replay) === (snap.usingReplay ?? Boolean(completed?.replay));
    });
    const recent = comparable.slice(-7).map(row => row.diagnostics.roundSeconds).sort((a, b) => a - b);
    const mid = Math.floor(recent.length / 2);
    const median = recent.length ? (recent[mid] + recent[Math.floor((recent.length - 1) / 2)]) / 2 : 0;
    const spent = Math.max(0, (snap.elapsed || 0) - measured.reduce((sum, row) => sum + row.diagnostics.roundSeconds, 0));
    const remaining = running ? Math.max(0, median * (snap.rounds - measured.length) - Math.min(spent, median)) : 0;
    const rating = currentMetric?.rating ?? currentMetric?.elo;
    const current = savedRound ? "第 " + savedRound + " 轮" + (rating == null ? "权重" : " · " + rating + " Elo")
      : snap.seedName ? "起始模型 · " + snap.seedName : origin;
    const actualDevice = info?.device || metrics.findLast(row => row.diagnostics?.device)?.diagnostics?.device || "";
    const started = Boolean(snap.runId || snap.compute || metrics.length);
    const execution = started ? computeLabel(snap.compute || "本机", actualDevice, snap.location) : "未启动";
    const nextCompute = configured ? "远程 · " + configured + " · 设备启动后核对"
      : computeLabel("本机", snap.localDevice);
    const lastDiag = metrics.at(-1)?.diagnostics || {};
    const parallelActors = Number.isInteger(info?.searchActors)
      ? info.searchActors : lastDiag.searchActors;
    const inferenceBackend = info?.inferenceBackend || lastDiag.inferenceBackend;
    const evaluation = learn?.evaluation;
    const evaluationLabel = ({
      gate:"晋级对弈", seed:"起始模型对照",
      random:"随机落子基准", reference:"参考模型复测",
    })[evaluation?.phase] || "模型评估";
    const updateStages = ["save", "evaluate", "complete", "transfer"];
    const updateProgress = Number(learn?.batches) > 0 ? (() => {
      const epochs = Math.max(1, Number(learn.epochs) || 1);
      const epoch = Math.min(epochs, Math.max(1, Number(learn.epoch) || 1));
      const batches = Math.max(1, Number(learn.batches) || 1);
      const done = updateStages.includes(learn.stage);
      const batch = done ? batches : Math.min(batches, Math.max(0, Number(learn.batch) || 0));
      const roundBatches = Math.max(batches, Number.isFinite(learn.roundBatches)
        ? learn.roundBatches : batches * epochs);
      const roundBatch = done ? roundBatches : Math.min(roundBatches,
        Number.isFinite(learn.roundBatch) ? learn.roundBatch : (epoch - 1) * batches + batch);
      return { epoch, epochs, batches, batch, roundBatch, roundBatches, done };
    })() : null;
    const roundProgress = evaluation
      ? evaluationLabel + " " + evaluation.completed + " / " + evaluation.total + " 局"
      : updateProgress
      ? updateProgress.done
        ? "更新已完成 " + updateProgress.roundBatch + " / " + updateProgress.roundBatches + " 批"
        : "第 " + updateProgress.epoch + " / " + updateProgress.epochs + " epoch · " +
          updateProgress.roundBatch + " / " + updateProgress.roundBatches + " 批"
      : learn?.gameTotal ? (snap.completedInRound || 0) + " / " + learn.gameTotal + " 局" : "—";
    const trainingRound = snap.rounds ? "第 " + (active ? (snap.round || metrics.length + 1) : metrics.length) +
      " / " + snap.rounds + " 轮" : "—";
    const updateStageText = updateProgress && learn.stage === "update"
      ? "第 " + updateProgress.epoch + " / " + updateProgress.epochs + " epoch · " +
        updateProgress.batch + " / " + updateProgress.batches + " 批"
      : learn?.stage === "save" ? "写入临时检查点" : "按批次反向传播";
    const playStageText = evaluation
      ? evaluationLabel + " " + evaluation.completed + " / " + evaluation.total + " 局"
      : learn?.stage === "selfplay" && learn.gameTotal
      ? "自对弈 " + (learn.games || 0) + " / " + learn.gameTotal + " 局" : "搜索与落子中";
    return {
      session: { id: snap.runId, phase:snap.phase, active, played:snap.games ?? null,
        compute: execution, device: actualDevice || null },
      games: snap.board?.length ? [{ board:snap.board, last:snap.last, ply:snap.ply,
        boardSize:snap.boardSize, gameId:snap.gameId }] : [],
      search: learn?.example || null,
      model: current,
      samples: snap.samples ?? null, targets:learn?.targets, generated:info?.generatedPositions ?? null,
      capabilities: tabs.gomoku,
      kpis: [["当前模型", current || "未训练"],
        ["已计入对局", count(snap.games)], [info?.latestBatch ? "最近批次 Loss" : "最近轮次 Loss", last ? num(lossOf(last), 3) : "—"],
        ["已计入训练局面", count(snap.samples)],
        ["当前棋局", snap.boardSize ? snap.boardSize + " 路 · 第 " + (snap.ply || 0) + " 手" : "—"],
        ["本轮进度", roundProgress],
        ["计算设备", execution],
        ["当前 Elo", completed?.elo ?? snap.seedRating ?? "—"],
        ["最近晋级评测", finite(completed?.gateScoreRate)
          ? num(completed.gateScoreRate * 100, 1) + "% · " + (completed.accepted ? "晋级" : "未晋级") : "—"],
        ["自对弈 · 黑胜 / 白胜 / 和", lastGame
          ? [lastGame.blackWins, lastGame.whiteWins, lastGame.draws].join(" / ") : "—"],
        ...(Number.isInteger(lastGame?.uniqueGames) ? [["独立对局 / 重复棋局",
          lastGame.uniqueGames + " / " + (lastGame.duplicateGames ?? 0)]] : []),
        ...(Number.isInteger(lastGame?.uniqueOpenings) ? [["独立开局 / 开局多样性",
          lastGame.uniqueOpenings + " · " + num((lastGame.openingDiversity ?? 0) * 100, 1) + "%"]] : []),
        ...(Number.isInteger(lastGame?.duplicatePositions) ? [["重复中后盘局面",
          count(lastGame.duplicatePositions) + " · " + num((lastGame.repeatedPositionRate ?? 0) * 100, 1) + "%"]] : []),
        ...(finite(lastGame?.selfPlayPolicyEntropy) ? [["自对弈策略熵（nat）",
          num(lastGame.selfPlayPolicyEntropy, 3)]] : []),
        ...(measured.length ? [["最近一轮耗时", num(measured.at(-1).diagnostics.roundSeconds, 1) + " 秒"]] : []),
        ...(remaining > 0 ? [["同配置近 " + recent.length + " 轮中位数", "约剩 " + Math.ceil(remaining / 60) + " 分钟"],
          ["预计完成", new Date(Date.now() + remaining * 1000).toLocaleString("zh-CN", {
            month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false })]] : []),
        ["训练轮次", trainingRound]],
      stages:[
        phaseStep(0, "自我对弈", playStageText, "等待开始"),
        phaseStep(1, "数据采集", "整理策略与价值目标", "待生成"),
        phaseStep(2, "网络训练", updateStageText, "待训练"),
        phaseStep(3, "暂存权重", "写入临时检查点", "待暂存"),
        phaseStep(4, "模型评估", evaluation
          ? evaluationLabel + " " + evaluation.completed + " / " + evaluation.total
            + " 局 · " + evaluation.wins + " 胜 " + evaluation.draws + " 和 " + evaluation.losses + " 负"
          : "换色对弈与 Elo 评估", "待评估"),
      ],
      compute:[["实际执行设备", execution], ["下次计算位置", nextCompute],
        ["底层设备", actualDevice ? actualDevice.toUpperCase() : "未报告"],
        ["自对弈局面 / 秒", num(info?.positionsPerSecond)],
        ...(info?.updatePrecision ? [["参数更新精度", info.updatePrecision.toUpperCase()]] : []),
        ...(info?.ratingGraphs ? [["对局评测", "CUDA Graph · 原精度"]] : []),
        ["已完成优化批次", count(info?.updates)], ["优化器学习率", finite(info?.learningRate) ? String(info.learningRate) : "—"],
        ["最近梯度范数", num(last?.gradNorm ?? last?.diagnostics?.gradNorm, 3)],
        ["策略熵（nat）", num(last?.policyEntropy ?? last?.diagnostics?.policyEntropy, 3)],
        ...(Number.isInteger(info?.cpuThreads) ? [["训练 CPU 线程", info.cpuThreads + " 线程"]] : []),
        ...(Number.isInteger(parallelActors) ? [["搜索并行度",
          parallelActors > 0 ? parallelActors + " 个 actor" : "串行"]] : []),
        ...(inferenceBackend ? [["推理路径", inferenceLabel(inferenceBackend)]] : [])],
      trend:{ title:"训练趋势", note:"策略损失 + 价值损失 × " + (info?.valueWeight ?? metrics.at(-1)?.diagnostics?.valueWeight ?? 1) + "。棋力见独立评估集上的换色对局。", label:"总损失",
        points:metrics.map(m => [m.round, lossOf(m)]) },
    };
  }

  function adapt(mode, raw, configured) {
    return mode === "go" ? adaptGo(raw, configured) : adaptGomoku(raw, configured);
  }

  function shouldMonitor(mode, pane, task) {
    return (mode === "go" || mode === "gomoku") && pane === "compute"
      && ["starting", "running", "stopping"].includes(task?.phase);
  }

  function create(doc, api) {
    const byId = id => doc.getElementById(id);
    const snapshots = { go: null, gomoku: null }, config = { go: null, gomoku: null };
    const keys = new WeakMap();
    const utilization = [];
    let monitorTimer, monitoring, monitorGeneration = 0;
    function node(tag, text, className) {
      const elem = doc.createElement(tag);
      if (text !== undefined) elem.textContent = text;
      if (className) elem.className = className;
      return elem;
    }
    function patch(id, data, draw) {
      const target = byId(id);
      const key = JSON.stringify(data);
      if (keys.get(target) === key) return;
      keys.set(target, key);
      target.replaceChildren(...draw(data));
    }
    const metricRows = rows => rows.map(([label, value]) => {
      const tile = node("div");
      tile.append(node("dt", label), node("dd", value));
      return tile;
    });
    function renderTrend(trend) {
      const title = node("h2", trend.title, "report-panel-title");
      const note = node("p", trend.note, "dashboard-note");
      const points = trend.points.filter(pair => finite(pair[0]) && finite(pair[1]));
      if (!points.length) return [title, note, node("p", "任务产生实际数据后显示曲线。", "room-trend-empty")];
      const svg = (tag, attrs = {}) => {
        const x = doc.createElementNS("http://www.w3.org/2000/svg", tag);
        for (const [k, v] of Object.entries(attrs)) x.setAttribute(k, v);
        return x;
      };
      const peak = trend.percent ? 1 : Math.max(0.01, ...points.map(([, y]) => y));
      const x0 = points[0][0], span = points.at(-1)[0] - x0;
      const pos = ([x, y]) => [span ? 47 + (x - x0) / span * 530 : 312, 128 - y / peak * 102];
      const view = svg("svg", { viewBox:"0 0 600 158", role:"img", "aria-label":trend.label, class:"room-trend" });
      for (const fraction of [0, .5, 1]) {
        const y = 128 - fraction * 102;
        const label = svg("text", { x:43, y:y + 4, "text-anchor":"end" });
        label.textContent = trend.percent ? Math.round(fraction * 100) + "%" : (peak * fraction).toFixed(2);
        view.append(svg("path", { d:"M47 " + y + "H577", class:"room-trend-grid" }), label);
      }
      view.append(svg("polyline", { points:points.map(p => pos(p).join(",")).join(" "), class:"room-trend-line" }));
      points.forEach((point, index) => {
        const [cx, cy] = pos(point);
        const dot = svg("circle", { cx, cy, r: index === points.length - 1 ? 4.5 : points.length >= 18 ? 2 : 3,
          class:"room-trend-dot" });
        const marker = svg("title");
        marker.textContent = "第 " + point[0] + (trend.percent ? " 手：" + (point[1] * 100).toFixed(1) + "%" : " 轮：" + point[1].toFixed(4));
        dot.append(marker);
        view.append(dot);
      });
      const [lastX, lastY] = pos(points.at(-1));
      const latest = svg("text", { x: Math.min(568, lastX), y: Math.max(13, lastY - 9),
        "text-anchor":"end", class:"room-trend-value" });
      latest.textContent = trend.percent ? (points.at(-1)[1] * 100).toFixed(1) + "%" : points.at(-1)[1].toFixed(4);
      view.append(latest);
      const axis = svg("text", { x:312, y:149, "text-anchor":"middle" });
      axis.textContent = "第 " + x0 + (span ? "–" + points.at(-1)[0] : "") + (trend.percent ? " 手" : " 轮");
      view.append(axis);
      return [title, note, view];
    }

    function renderHost(sample, failed = false) {
      const remote = sample?.scope === "remote-host";
      const origin = remote ? "远程实例" : sample?.scope === "local-host" ? "本机" : "";
      const host = remote && sample.host ? " · " + sample.host : "";
      byId("room-host-title").textContent = (origin ? origin + " " : "") + "CPU / GPU 利用率" + host;
      const cpuLabel = sample?.cpuCores ? "CPU · 实例配额 " + sample.cpuCores + " 核"
        : remote ? "CPU · 远程整机" : origin ? "CPU · 整机" : "CPU";
      const percent = value => finite(value) ? value.toFixed(1) + "%" : "—";
      const gpuLabel = sample?.gpuScope === "busiest-engine" ? "GPU · 最忙引擎"
        : sample?.gpuScope === "busiest-device" ? "GPU · 最忙设备" : "GPU";
      patch("room-host-metrics", [
        [cpuLabel, percent(sample?.cpuPercent)], [gpuLabel, percent(sample?.gpuPercent)],
      ], metricRows);
      const trail = utilization.map(entry => [entry.sampledAt, entry.cpuPercent, entry.gpuPercent, entry.gpuSampledAt]);
      patch("room-host-trend", { trail, failed, origin, active: !!monitoring, hasGpu: finite(sample?.gpuPercent),
        source: sample?.gpuSource }, data => {
        const meta = !data.active ? "任务启动后显示执行主机的负载。"
          : data.failed ? "暂时无法读取执行主机的负载，正在重试。"
          : !data.trail.length ? "正在读取执行主机的负载…"
          : !data.hasGpu ? "暂时无法读取 GPU 利用率。"
          : data.source === "nvidia-smi" ? "GPU 显示可见 NVIDIA 设备中的最高利用率。"
          : "GPU 显示 Windows 最忙引擎的利用率。";
        const note = node("p", meta, "dashboard-note");
        if (!data.trail.length) return [note];
        const svg = (tag, attrs = {}) => {
          const n = doc.createElementNS("http://www.w3.org/2000/svg", tag);
          for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
          return n;
        };
        const graph = svg("svg", { viewBox: "0 0 600 158", role: "img", "aria-label": "近 40 次" + data.origin + " CPU 与 GPU 采样", class: "room-trend" });
        for (const mark of [0, 50, 100]) {
          const y = 127 - mark;
          const label = svg("text", { x: 42, y: y + 4, "text-anchor": "end" });
          label.textContent = mark + "%";
          graph.append(svg("path", { d: "M48 " + y + "H576", class: "room-trend-grid" }), label);
        }
        const oldest = data.trail[0][0];
        const span = Math.max(data.trail.at(-1)[0], data.trail.at(-1)[3] || 0) - oldest;
        for (const [index, style] of [[1, "cpu"], [2, "gpu"]]) {
          let previous;
          data.trail.forEach(row => {
            const stamp = index === 1 ? row[0] : row[3];
            if (!finite(row[index]) || !finite(stamp)) { previous = null; return; }
            if (stamp < oldest || stamp === previous?.ts) return;
            const x = span ? 48 + (stamp - oldest) * 528 / span : 312;
            const y = 127 - row[index];
            if (previous && stamp - previous.ts <= (index === 1 ? 4 : 9)) {
              graph.append(svg("path", { d: "M" + previous.x + " " + previous.y + "L" + x + " " + y, class: "monitor-" + style + " monitor-line" }));
            }
            const dot = svg("circle", { cx: x, cy: y, r: 2.5, class: "monitor-" + style });
            const hover = svg("title");
            hover.textContent = style.toUpperCase() + " " + percent(row[index]);
            dot.append(hover);
            graph.append(dot);
            previous = { x, y, ts: stamp };
          });
        }
        const legend = node("div", undefined, "room-monitor-legend");
        legend.append(node("span", "CPU", "monitor-legend-cpu"), node("span", "GPU", "monitor-legend-gpu"));
        return [legend, graph, note];
      });
    }

    function monitor(mode, pane) {
      const task = snapshots[mode];
      const active = shouldMonitor(mode, pane, task);
      const key = active ? mode + ":" + task.runId : null;
      if (monitoring === key) return;
      monitoring = key;
      const revision = ++monitorGeneration;
      clearTimeout(monitorTimer);
      utilization.length = 0;
      renderHost(null);
      if (!active) return;
      async function sample() {
        try {
          const reading = await api("/api/host-metrics?mode=" + mode);
          if (revision !== monitorGeneration) return;
          if (reading.runId !== task.runId || reading.scope === "idle") {
            utilization.length = 0;
            renderHost(null);
            return;
          }
          if (finite(reading.sampledAt) && reading.sampledAt !== utilization.at(-1)?.sampledAt) {
            if (utilization.length === 40) utilization.shift();
            utilization.push(reading);
          }
          renderHost(reading, reading.failed);
        } catch {
          if (revision === monitorGeneration) renderHost(null, true);
        } finally {
          if (revision === monitorGeneration) monitorTimer = setTimeout(sample, 1350);
        }
      }
      sample();
    }

    function render(mode, pane) {
      monitor(mode, pane);
      const vm = adapt(mode, snapshots[mode], config[mode]);
      if (mode === "gomoku") {
        const panel = byId("continuous-" + pane);
        if (panel) panel.hidden = !vm.sampleRows;
        if (vm.sampleRows && pane === "search") patch("continuous-quota", vm.quotaRows, metricRows);
        if (vm.sampleRows && pane === "evaluation") patch("continuous-results", vm.evalRows, metricRows);
      }
      if (pane === "overview") {
        patch("room-kpis", vm.kpis, metricRows);
        patch("room-stage-list", vm.stages, stages => stages.map(({ label, status, tone }) => {
          const row = node("li");
          row.dataset.tone = tone;
          const dot = node("span", "", "room-stage-dot");
          dot.setAttribute("aria-hidden", "true");
          row.append(dot, node("strong", label), node("span", status, "room-stage-state"));
          return row;
        }));
        patch("room-trend-panel", vm.trend, renderTrend);
      } else if (pane === "compute") {
        patch("room-compute-metrics", vm.compute, metricRows);
      } else if (pane === "samples" && mode === "gomoku") {
        const [loss, draw, win] = vm.targets || [];
        patch("room-sample-metrics", vm.sampleRows || [["已计入训练局面", count(vm.samples)], ["本次已生成局面", count(vm.generated)],
          ["本轮价值目标：胜 / 和 / 负", vm.targets ? [win, draw, loss].map(count).join(" / ") : "—"]], metricRows);
      }
    }

    return {
      gomoku(snapshot) { snapshots.gomoku = snapshot; },
      go(snapshot) { snapshots.go = snapshot; },
      configured(mode, alias) { config[mode] = alias; },
      render,
      monitor,
    };
  }

  const api = { adapt, tabs, create, shouldMonitor, computeLabel, inferenceLabel };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof window !== "undefined") window.QixiTrainingRoom = api;
})();
