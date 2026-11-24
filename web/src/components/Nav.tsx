/** 底部 5 tab。和 App 一致：今日 / 教练 / 小组 / 历史 / 我的。
 *
 * 迁移期：今日、计划、历史是 SPA 页；教练、小组、我的还是旧页面。旧页面的
 * 地址「装了 App」和「在浏览器里」不一样，所以带 `legacy` 的那几个走
 * `legacyHref()`：App 注入 `/ai`、`/groups`、`/me`，浏览器用 `/app/ai`、`/w`。
 *
 * 小组在浏览器里是 SPA（M4 做的实时榜单），App 里暂时回旧页面——组数据要云端
 * 那份共享状态，本机没有。等 M6 把旧小组页拆掉时一起解决。
 */
import { legacyHref } from "../lib/native";

type Tab = {
  key: string;
  label: string;
  href: string;
  icon: string;
  legacy?: "coach" | "group" | "me";
};

const TABS: Tab[] = [
  { key: "today", label: "今日", href: "/next", icon: "ic-today" },
  { key: "coach", label: "教练", href: "/app/ai", icon: "ic-coach", legacy: "coach" },
  { key: "group", label: "小组", href: "/next/group", icon: "ic-group", legacy: "group" },
  { key: "history", label: "历史", href: "/next/history", icon: "ic-history" },
  { key: "me", label: "我的", href: "/app/me", icon: "ic-me", legacy: "me" },
];

export type TabKey = "today" | "coach" | "group" | "history" | "me" | "plan";

export function Nav({ active }: { active: TabKey }) {
  return (
    <nav className="nav" aria-label="主导航">
      {TABS.map((t) => (
        <a
          key={t.key}
          href={t.legacy ? legacyHref(t.legacy, t.href) : t.href}
          className={t.key === active ? "on" : ""}
          aria-current={t.key === active ? "page" : undefined}
        >
          <Icon name={t.icon} />
          <span>{t.label}</span>
        </a>
      ))}
    </nav>
  );
}

/** 5 个小图标：1.5px 线性，24 视框。不引图标库，一共 5 条路径。 */
function Icon({ name }: { name: string }) {
  const common = {
    width: 22,
    height: 22,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.6,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };
  switch (name) {
    case "ic-coach":
      return (
        <svg {...common}>
          <path d="M20 12a7 7 0 0 1-7 7H8l-3 2v-4.2A7 7 0 0 1 4 12a7 7 0 0 1 7-7h2a7 7 0 0 1 7 7Z" />
        </svg>
      );
    case "ic-group":
      return (
        <svg {...common}>
          <circle cx="9" cy="8" r="3" />
          <path d="M3.5 19a5.5 5.5 0 0 1 11 0" />
          <path d="M16 5.5a3 3 0 0 1 0 5.6M17.5 14.2A5.5 5.5 0 0 1 20.5 19" />
        </svg>
      );
    case "ic-history":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="8" />
          <path d="M12 8v4.2l2.8 1.8" />
        </svg>
      );
    case "ic-me":
      return (
        <svg {...common}>
          <circle cx="12" cy="8.5" r="3.4" />
          <path d="M5 20a7 7 0 0 1 14 0" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2.2M12 19.8V22M2 12h2.2M19.8 12H22M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19" />
        </svg>
      );
  }
}
