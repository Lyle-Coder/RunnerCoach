/** 教练相关的失败卡：说清下一步，而不是只给一句红字。
 *
 * 为什么单独一个组件：教练首页、体重、对话三处都要这套映射。抄三份的话，
 * 迟早出现「体重页说去设置、对话页说重试」这种同一个错误两种建议。
 */
import { gcAction } from "../lib/native";

/** kind → [标题, 下一步, 动作]。kind 来自 `aiapi` / `llm.LLMError.as_dict()`。 */
export const AI_ERR: Record<string, [string, string, "setting" | "retry"]> = {
  off: ["AI 是关着的", "在「我的 → AI 模型服务」里打开就能用。", "setting"],
  config: ["还没配置模型", "填一个 API 密钥，或换成平台额度。", "setting"],
  auth: ["密钥无效", "检查是否复制完整，或重新登录。", "setting"],
  quota: ["额度不够", "上游余额用完了，充值或换兑换码。", "setting"],
  rate: ["太频繁了", "等 30 秒再试。", "retry"],
  net: ["网络到不了", "检查手机网络；平台额度还需要电脑上的隧道。", "retry"],
  data: ["数据读不到", "先在 App 里同步一次。", "retry"],
  upstream: ["模型服务出错", "多半是上游临时故障，稍后重试。", "retry"],
  pay_off: ["在线支付未开通", "用兑换码充值，或找管理员。", "setting"],
  request: ["请求被拒绝", "换个模型试试，或检查模型名。", "retry"],
};

export function AiError(props: {
  kind: string;
  detail?: string;
  onRetry?: () => void;
}) {
  const [title, hint, todo] = AI_ERR[props.kind] || ["出错了", "", "retry"];
  const dup = !props.detail || props.detail === title
    || (props.detail || "").startsWith(title);
  return (
    <div className="err">
      <b>{title}</b>
      {/* 上游/服务端那句话常和标题是同一件事（「还没配置模型服务」），
          重复印一遍只会让人以为出了两个错 */}
      {dup ? null : <div className="errmsg">{props.detail}</div>}
      {hint ? <p className="note">{hint}</p> : null}
      <div className="pdsave" style={{ marginTop: 8 }}>
        {todo === "setting" ? (
          <button
            type="button"
            className="btn sm primary"
            onClick={() => {
              // 先进新版的模型服务设置页（两边都能用）；它里面再给一条
              // 「在旧版设置里管理」给平台额度/充值那些还没搬的东西
              if (!gcAction("aiSettings")) window.location.href = "/next/ai/settings";
            }}
          >
            去设置
          </button>
        ) : null}
        {props.onRetry ? (
          <button type="button" className="btn sm ghost" onClick={props.onRetry}>
            重试
          </button>
        ) : null}
      </div>
    </div>
  );
}
