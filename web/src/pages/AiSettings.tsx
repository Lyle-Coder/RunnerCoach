/** 模型服务设置（`/next/ai/settings`）。
 *
 * 这一页是新版教练页能否顶替旧 `/ai` 的关键：旧页把「开关 + 供应商 + 密钥 +
 * 平台额度」塞在一个抽屉里（`aiui` 的 sheet），而新版原来只有一个
 * `gcAction("aiSettings")`——在浏览器里点了没反应，App 里跳出去就回不来。
 *
 * 分工：
 * - 自配 API：这一页全包（供应商预设 / 地址 / 模型 / 密钥 / 验证方式 / 温度）。
 * - 平台额度：短信登录与充值仍在旧页（`/ai?legacy=1#settings`），这里只显示
 *   当前状态并给一句明确的去处——把登录、额度、账单搬一半进来，比不搬更乱。
 *
 * 密钥只回显前 4 位（`api_key_hint`）：输入框留空＝不改，避免「保存一次就把
 * 密钥清成 4 个点」。
 */
import { useEffect, useState } from "react";
import {
  fetchAiConfig,
  saveAiConfig,
  testAi,
  type AiConfig,
} from "../api/ai";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import { gcAction } from "../lib/native";

export function AiSettings() {
  const meta = metaOf("/ai/settings");
  const [cfg, setCfg] = useState<AiConfig | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState("");

  // 表单草稿：只放改过的字段，保存时按差异提交
  const [mode, setMode] = useState<"own" | "platform">("own");
  const [enabled, setEnabled] = useState(true);
  const [provider, setProvider] = useState("");
  const [base, setBase] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [auth, setAuth] = useState("");
  const [temp, setTemp] = useState("0.7");
  const [auto, setAuto] = useState(true);

  function fill(c: AiConfig) {
    setCfg(c);
    setMode(c.mode === "platform" ? "platform" : "own");
    setEnabled(c.ai_enabled);
    setProvider(c.provider);
    setBase(c.base_url_custom ? c.base_url : "");
    setModel(c.model_custom ? c.model : "");
    setKey("");
    setAuth(c.auth_style || "");
    setTemp(String(c.temperature ?? 0.7));
    setAuto(Boolean(c.auto_advice));
  }

  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const c = await fetchAiConfig();
        if (alive) fill(c);
      } catch (e) {
        if (alive) setErr((e as Error)?.message || "读不到配置");
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  async function save() {
    if (!cfg) return;
    const patch: Record<string, unknown> = {};
    if (mode !== cfg.mode) patch.mode = mode;
    if (enabled !== cfg.ai_enabled) patch.ai_enabled = enabled;
    if (provider !== cfg.provider) {
      // 换供应商要连地址和模型一起清，否则会继续用上一家的
      patch.provider = provider;
      patch.base_url = "";
      patch.model = "";
    } else {
      const baseCustom = cfg.base_url_custom ? cfg.base_url : "";
      if (base.trim() !== baseCustom) patch.base_url = base.trim();
      const modelCustom = cfg.model_custom ? cfg.model : "";
      if (model.trim() !== modelCustom) patch.model = model.trim();
    }
    if (key.trim()) patch.api_key = key.trim();
    if ((cfg.auth_style || "") !== auth) patch.auth_style = auth;
    const t = Number(temp);
    if (Number.isFinite(t) && t !== cfg.temperature) patch.temperature = t;
    if (auto !== cfg.auto_advice) patch.auto_advice = auto;

    if (!Object.keys(patch).length) {
      setMsg("没有改动");
      return;
    }
    setSaving(true);
    setErr("");
    setMsg("");
    try {
      const c = await saveAiConfig(patch);
      fill(c);
      setMsg(c.msg || "已保存");
    } catch (e) {
      setErr((e as Error)?.message || "没保存成功");
    } finally {
      setSaving(false);
    }
  }

  async function runTest() {
    setTesting(true);
    setTest("");
    try {
      const r = await testAi();
      setTest(
        r.ok
          ? `连接正常 · ${r.model || ""}${r.elapsed ? ` · ${r.elapsed}s` : ""}${
              r.reply ? ` · 回复「${r.reply}」` : ""
            }`
          : r.error || "连不上",
      );
    } finally {
      setTesting(false);
    }
  }

  const prov = cfg?.providers.find((p) => p.id === provider);

  return (
    <main className="app">
      <BackLink meta={meta} />
      <h1>模型服务</h1>

      {err ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>没拿到配置</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      {!cfg ? (
        <div className="card empty">
          <b>正在读配置…</b>
        </div>
      ) : (
        <>
          <section className="card">
            <span className="eyebrow">总开关</span>
            <p className="note">
              关掉后，教练建议、看板点评、饮食照片识别都会暂停，设置保留。
            </p>
            <div className="tripkinds">
              {[
                { on: true, label: "开启 AI" },
                { on: false, label: "关闭 AI" },
              ].map((b) => (
                <button
                  key={b.label}
                  type="button"
                  className={enabled === b.on ? "on" : ""}
                  onClick={() => setEnabled(b.on)}
                >
                  {b.label}
                </button>
              ))}
            </div>
          </section>

          <section className="card">
            <span className="eyebrow">用哪个模型</span>
            {cfg.platform_quota ? (
              <div className="tripkinds" style={{ marginTop: 8 }}>
                {[
                  { id: "own" as const, label: "自配 API" },
                  { id: "platform" as const, label: "平台额度" },
                ].map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    className={mode === m.id ? "on" : ""}
                    onClick={() => setMode(m.id)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            ) : null}

            {mode === "platform" ? (
              <>
                <p className="note" style={{ marginTop: 8 }}>
                  {cfg.has_platform_token
                    ? `已登录（${cfg.platform_hint}），额度与充值在旧版设置里。`
                    : "还没在平台上登录。登录、额度与充值仍在旧版设置里。"}
                </p>
                <div className="pdsave">
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => {
                      // App 里有原生设置页；浏览器退回旧页的抽屉
                      if (!gcAction("aiSettings")) {
                        window.location.href = "/ai?legacy=1#settings";
                      }
                    }}
                  >
                    在旧版设置里管理
                  </button>
                </div>
              </>
            ) : (
              <>
                <label className="nfld">
                  <span>模型服务商</span>
                  <select
                    className="input"
                    value={provider}
                    onChange={(e) => setProvider(e.target.value)}
                  >
                    {cfg.providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                  {prov?.note ? <i className="note">{prov.note}</i> : null}
                </label>

                <label className="nfld">
                  <span>API 地址（留空用预设）</span>
                  <input
                    className="input"
                    value={base}
                    placeholder={prov?.base_url || ""}
                    autoCapitalize="off"
                    spellCheck={false}
                    onChange={(e) => setBase(e.target.value)}
                  />
                </label>

                <label className="nfld">
                  <span>模型名称</span>
                  <input
                    className="input"
                    value={model}
                    placeholder={prov?.model || ""}
                    autoCapitalize="off"
                    spellCheck={false}
                    onChange={(e) => setModel(e.target.value)}
                  />
                </label>

                <label className="nfld">
                  <span>API 密钥</span>
                  <input
                    className="input"
                    type="password"
                    value={key}
                    placeholder={cfg.has_key ? `已配置：${cfg.api_key_hint}` : "sk-…"}
                    autoCapitalize="off"
                    spellCheck={false}
                    onChange={(e) => setKey(e.target.value)}
                  />
                  <i className="note">
                    {cfg.has_key
                      ? "留空表示不改动。密钥只存在这台手机上。"
                      : "密钥只存在这台手机上，不上传。"}
                    {prov?.key_url ? (
                      <>
                        {" "}
                        · <a href={prov.key_url}>去申请</a>
                      </>
                    ) : null}
                  </i>
                </label>

                <label className="nfld">
                  <span>身份验证方式</span>
                  <select
                    className="input"
                    value={auth}
                    onChange={(e) => setAuth(e.target.value)}
                  >
                    <option value="">自动识别（推荐）</option>
                    <option value="bearer">Authorization: Bearer</option>
                    <option value="x-api-key">x-api-key</option>
                    <option value="both">两种都用</option>
                  </select>
                </label>

                <label className="nfld">
                  <span>温度（0–1.5，越低越稳）</span>
                  <input
                    className="input num"
                    inputMode="decimal"
                    value={temp}
                    onChange={(e) => setTemp(e.target.value)}
                  />
                </label>

                <div className="nfld">
                  <span>每天自动生成建议</span>
                  <div className="tripkinds">
                    {[
                      { on: true, label: "自动" },
                      { on: false, label: "我问了再算" },
                    ].map((b) => (
                      <button
                        key={b.label}
                        type="button"
                        className={auto === b.on ? "on" : ""}
                        onClick={() => setAuto(b.on)}
                      >
                        {b.label}
                      </button>
                    ))}
                  </div>
                </div>
              </>
            )}

            <div className="pdsave">
              <button
                type="button"
                className="btn sm primary"
                disabled={saving}
                onClick={() => void save()}
              >
                {saving ? "保存中…" : "保存"}
              </button>
              <button
                type="button"
                className="btn sm ghost"
                disabled={testing || mode === "platform"}
                onClick={() => void runTest()}
              >
                {testing ? "测试中…" : "测试连接"}
              </button>
              <span className="note">
                {cfg.configured ? "当前配置可用" : "还没配好，教练建议会失败"}
              </span>
            </div>
            {test ? (
              <p className="note" style={{ marginTop: 6 }}>
                {test}
              </p>
            ) : null}
            {isNative() ? null : (
              <p className="note">
                网页版没有本机密钥，这里改的是那台手机上的设置。
              </p>
            )}
          </section>
        </>
      )}
    </main>
  );
}
