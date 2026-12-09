# `window.__DIRECTOR__` 导演接口契约（contract 1）

本文只描述 **引擎运行时真实实现的行为**（`studio/overlay.js` 的 `handshake / director / hook / anchor` 与 `studio/player.py` 的调用时序）。
页面不挂载 `window.__DIRECTOR__` 时引擎完全正常工作：所有 `director` 动作直接走 `fallback`，`anchor` 改用动作自带的 `selector`。

接口是**可选、有界、只增不破**的：每一次对页面的调用都有超时；页面卡死、抛异常、缺方法都不会拖垮录制，也不会让兜底执行两次。

## 1. 对象形状

```js
window.__DIRECTOR__ = {
  version: 1,                       // 任意可 JSON 化的值，仅写入报告
  hello(ctx)        { ... },        // 可选：能力协商，返回值（可 JSON 化）写入报告
  ready()           { ... },        // 可选：返回 Promise / 布尔 / 其他值，见 §2
  supports(cmd)     { ... },        // 可选：返回 false 表示「不支持该命令」，直接走兜底
  getAnchor(target) { ... },        // 可选：语义锚点 → selector 或矩形，见 §5
  <命令名>(args)    { ... },        // 任意同名方法：director 动作的 command
  dispatch(cmd, args) { ... },      // 可选：通用命令入口（与 exec / invoke 互为备选，见 §4）
  exec(cmd, args)     { ... },
  invoke(cmd, args, opts) { ... },
  onRecordStart(p) {}, onRecordStop(p) {},        // 可选：录制生命周期，见 §3
  onSceneEnter(c)  {}, onSceneExit(c)  {},        // 可选：分镜生命周期，见 §3
};
```

所有函数既可同步返回也可返回 Promise。

## 2. 握手：`hello` → `ready`

页面加载并安装引擎覆盖层后（`stage.settle_ms` 之后）立即握手，整个握手共用 **一个** 超时 `stage.ready_timeout_ms`（默认 8000ms）。

1. 依次找第一个存在的方法并调用：`hello(ctx)` → `getCapabilities()` → `capabilities()`（后两者不带参数）。返回值写入报告 `handshake.caps`，用的是哪个写入 `handshake.via`。
2. 取 `ready`：
   * 是函数：调用它；返回 Promise 则等待其完成（`readyVia: "promise"`）。
   * 不是函数：直接读取属性；值为 `false` 时每 50ms 轮询一次直到不再是 `false`（`readyVia: "poll"`）。
   * 返回/属性为其他值或 `undefined`：视为已就绪。
3. 成功 → `handshake.status = "ok"`。超时 → `"timeout"`，抛异常 → `"error"`。

握手 **失败只产生一条警告，不中止**：之后命令、钩子、锚点仍会尝试调用（各自仍有界超时）。

`hello(ctx)` 收到的 `ctx`：

| 字段 | 值 |
|---|---|
| `engine` | `"w2v"` |
| `contract` | `1` |
| `mode` | `"record"`（正式录屏）或 `"dry-run"`（预演） |
| `aspect` | `"16:9"` 或 `"9:16"` |
| `viewport` | `{ width, height }` |
| `fps` | `30` |
| `timeScale` | `1` |

## 3. 生命周期钩子（仅 `mode = "record"` 时调用，dry-run 不调用）

| 时机 | 依次尝试的方法名（只调用第一个存在的） | 参数 |
|---|---|---|
| 屏幕流启动、第 0 毫秒之前 | `onRecordStart` | `{ fps, aspect, total_duration_ms }` |
| 每镜起点 | `onSceneEnter` → `onStageEnter` → `onSceneStart` | 分镜上下文（下表） |
| 每镜截止时刻前 120ms | `onSceneExit` → `onStageExit` → `onSceneEnd` | 同上 |
| 全部分镜结束、停止录屏之前 | `onRecordStop` → `onRecordEnd` | `{ total_duration_ms }` |

分镜上下文：`{ id, sceneId, index, duration_ms, targetDurationMs, aspect, viewport: { width, height } }`。

钩子超时 `stage.hook_timeout_ms`（默认 2500ms）。钩子 **超时或抛异常只记录并忽略**（写入报告 `director.hooks[]` 与 `warnings`，不触发兜底、不中断录制）；`onSceneExit` 在截止前 120ms 触发，保证钩子耗时不会把下一镜起点往后拖。

## 4. 命令：`director` 动作

```json
{ "type": "director", "command": "pulseCard", "args": { "n": 2 },
  "timeout_ms": 3000,
  "fallback": [ { "type": "click", "selector": "#btnFallback" } ] }
```

`command` 也可写成 `method`。`args` 缺省为 `{}`。`timeout_ms` 缺省取 `stage.command_timeout_ms`（默认 5000ms）。

执行顺序（页面端，全部在同一个超时内）：

1. 若存在 `supports` 且 `await supports(cmd)` 返回 `false`（该调用自身最多等 `min(1000, timeout)`ms，超时/异常按「不确定」处理继续往下走）→ 状态 `unsupported`。
2. 选择入口，取第一个可用的：
   1. **同名方法** `D[cmd](args)`（`cmd` 不在保留名单内时）；
   2. `D.dispatch(cmd, args)`；
   3. `D.exec(cmd, args)`；
   4. `D.invoke(cmd, args, { recording: true })`；
   5. 都没有 → `unsupported`。
   保留名单（这些名字不会被当作「同名方法」直接调用，只会走 dispatch/exec/invoke）：
   `version hello capabilities getCapabilities ready supports getAnchor dispatch exec invoke reset setTimeScale pauseAnimations seek stepFrame onRecordStart onRecordStop onRecordEnd onSceneEnter onSceneExit onSceneStart onSceneEnd onStageEnter onStageExit`。
3. 结果判定：
   * 返回对象且 `ok === false` → `failed`（`message` 取其 `error` 字段）；
   * 其余（含 `undefined`）→ `ok`，返回值经 JSON 化写入报告。
   * 抛出异常 → `error`；超过超时 → `timeout`（Python 侧另有 `timeout + 1.5s` 的兜底，页面彻底卡死也会放弃）。

状态汇总与处理：

| 状态 | 含义 | 兜底 `fallback` | 额外记录 |
|---|---|---|---|
| `ok` | 命令成功 | **不执行** | 无 |
| `absent` | 页面没有 `window.__DIRECTOR__` | 执行 **一次** | 报告备注 `director.notes[]` |
| `unsupported` | `supports()` 为 false，或无同名方法且无 dispatch/exec/invoke | 执行 **一次** | 报告备注 `director.notes[]` |
| `failed` / `error` / `timeout` | 返回 `ok:false` / 抛异常 / 超时 | 执行 **一次** | 警告 `warnings[]` |

每次 `director` 动作无论结果如何都会在 `director.calls[]` 留下一条（含 `status`、`via`、`message`、`ms`、`fallback_runs`）。

**兜底保证「有且仅有一次」**：同一个 director 动作最多执行一轮 `fallback`（`director.calls[].fallback_runs` 为 0 或 1）；引擎不会重试命令，也不会在兜底之后再次调用命令。命令超时后页面里迟到的完成不会再触发任何后续行为。`fallback` 里的动作按顺序执行；其中任何一个失败，会以 `director→fallback#k(类型)` 的形式带着 scene.id / 动作序号 / 选择器报错并以非零码退出。没有 `fallback` 时降级只留下记录。

## 5. 语义锚点：`getAnchor(target)`

`click` / `hover` / `scrollIntoView` / `spotlight` 动作可写 `"anchor": "名字"` 代替（或配合）`selector`。引擎调用 `getAnchor("名字")`，超时同命令（`timeout_ms` 或 `stage.command_timeout_ms`）。

合法返回值：

| 返回 | 含义 |
|---|---|
| `"#sel"`（字符串） | 等价于选择器 |
| `{ selector: "#sel" }` | 同上 |
| `{ x, y, width, height }` 或 `{ left, top, w, h }` 或 `{ rect: {...} }` | 视口坐标矩形（`width`、`height` 必须 > 0） |
| `null` / 其他 | 无效 |

矩形锚点的行为：`spotlight` 直接在该矩形上画聚光；`click` / `hover` 取矩形中心点（会限制在视口内，并要求该点真能命中元素，否则报错）；`scrollIntoView` 无元素可滚，直接略过。

**锚点不可用**（页面无导演接口、没有 `getAnchor`、返回无效、超时、抛异常）时：若动作同时写了 `selector`，改用 `selector` 并在报告备注里说明；没有 `selector` 则该动作失败并给出定位信息。锚点不会触发 `fallback` 列表（那只属于 `director` 动作）。

## 6. 报告里能看到什么

`recording-report.json → aspects.<tag>.director`：

```json
{
  "state": "present | absent",
  "handshake": { "status": "ok|timeout|error|absent", "version": 1, "caps": {}, "via": "hello", "readyVia": "promise", "ms": 122 },
  "calls": [ { "scene": "g3", "index": 1, "command": "noSuchCommand", "status": "unsupported", "via": null, "message": "…", "ms": 1, "fallback_runs": 1 } ],
  "hooks": [ { "status": "ok", "name": "onSceneEnter", "hook": "onSceneEnter", "scene": "g1", "ms": 0 } ],
  "notes": [ "scene.id=`g1` 第 2 个动作: 锚点 'temp-card' → selector '#cardTemp'" ]
}
```

## 7. 最小可用示例

```html
<script>
window.__DIRECTOR__ = {
  version: 1,
  hello(ctx) { return { name: "demo", commands: ["pulseCard"] }; },
  ready() { return new Promise(r => setTimeout(r, 100)); },
  getAnchor(t) { return t === "temp" ? "#cardTemp" : null; },
  pulseCard() { document.querySelector("#cardHum").classList.add("pulse"); return { ok: true }; },
  onSceneEnter(c) { console.log("enter", c.id); },
};
</script>
```

## 8. 与旧约定的兼容

* 只实现 `dispatch(cmd,args)` 或只实现 `exec(cmd,args)` 的页面：命令直接可用，无需同名方法。
* 把「就绪」写成布尔属性 `ready = false → true` 的页面：被轮询到变 `true` 为止（受 `ready_timeout_ms` 限制）。
* 钩子的别名（`onStageEnter/onSceneStart/onRecordEnd` 等）见 §3，同名多个时按表中顺序只调用第一个。
