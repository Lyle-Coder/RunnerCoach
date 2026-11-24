/** 隐私说明（`/next/privacy`）。
 *
 * 正文**不在这个文件里**：它是对外承诺，旧页 `/privacy` 与这一页必须一字不差，
 * 所以只有一份（`garmin_cn/privacytext.py`），通过 `GET /api/v1/privacy` 取回。
 * 这里只做排版：`**粗体**` 与换行。
 */
import { useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { getJSON } from "../api/client";

interface Section {
  title: string;
  text: string;
}

interface PrivacyDoc {
  ok: boolean;
  title: string;
  lede: string;
  chip: string;
  sections: Section[];
}

export function Privacy() {
  const meta = metaOf("/privacy");
  const [doc, setDoc] = useState<PrivacyDoc | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    getJSON<PrivacyDoc>("/api/v1/privacy")
      .then((d) => {
        if (alive) setDoc(d);
      })
      .catch((e: Error) => {
        if (alive) setErr(e.message || "读不到隐私说明");
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">隐私</div>
        <h1>{doc?.title || "隐私说明"}</h1>
        <div className="chips">
          {doc?.chip ? <span className="chip">{doc.chip}</span> : null}
        </div>
        {doc?.lede ? <p className="note">{doc.lede}</p> : null}
      </header>

      {err ? (
        <section className="card empty">
          <b>打不开</b>
          <p className="note">{err}</p>
        </section>
      ) : !doc ? (
        <section className="card sk" style={{ height: 220 }} />
      ) : (
        doc.sections.map((s) => (
          <section className="card" key={s.title}>
            <span className="eyebrow">{s.title}</span>
            <div className="ptext">{rich(s.text)}</div>
          </section>
        ))
      )}

      <p className="note" style={{ padding: "0 4px 8px" }}>
        这一页与 App 内的隐私说明、仓库里的「隐私说明.md」是同一套说法。
      </p>
    </main>
  );
}

/** `**粗体**` + 换行 → React 节点。正文是我们自己写的常量，不做 HTML 解析。 */
function rich(text: string) {
  return text.split("\n").map((line, li) => (
    <span key={li}>
      {line.split("**").map((seg, i) =>
        i % 2 ? <b key={i}>{seg}</b> : <span key={i}>{seg}</span>,
      )}
      {li < text.split("\n").length - 1 ? <br /> : null}
    </span>
  ));
}
