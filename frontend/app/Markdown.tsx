// react-markdown builds React elements and ignores raw HTML, so a reply can't inject markup.

import { ReactElement, ReactNode, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Citations } from "./types";

// [n] becomes a link the app turns into a button; a citation with no source is marked bad.
function linkedCitations(text: string, citations: Citations) {
  const known = new Set(citations.sources.map((source) => source.n));
  const linked = text.replace(/\[(\d+)\]/g, (whole, n) =>
    known.has(Number(n)) ? `[${n}](#cite-${n})` : `[${n}](#bad)`,
  );
  return citations.bad.reduce((result, bad) => {
    if (bad.startsWith("[")) return result;
    const escaped = bad.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return result.replace(new RegExp(escaped, "g"), `[${bad}](#bad-place)`);
  }, linked);
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [label, setLabel] = useState("Copy");

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setLabel("Copied");
    } catch {
      setLabel("Can't copy"); // the browser can refuse clipboard access
    }
    setTimeout(() => setLabel("Copy"), 1500);
  }

  return (
    <div className="code-block">
      <div className="code-block-header">
        <span>{language || "code"}</span>
        <button type="button" className="code-copy" onClick={copy}>
          {label}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function Markdown({
  text,
  citations,
  onCite,
}: {
  text: string;
  citations?: Citations;
  onCite?: (n: number) => void;
}) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          // A fenced block arrives as <pre><code class="language-x">...</code></pre>.
          pre({ children }) {
            const code = children as ReactElement<{ className?: string; children?: ReactNode }>;
            const language = /language-(\S+)/.exec(code.props.className ?? "")?.[1] ?? "";
            return <CodeBlock language={language} code={String(code.props.children ?? "").replace(/\n$/, "")} />;
          },
          a({ children, href }) {
            if (href?.startsWith("#cite-")) {
              return (
                <button type="button" className="citation" onClick={() => onCite?.(Number(href.slice(6)))}>
                  [{children}]
                </button>
              );
            }
            if (href === "#bad") return <span className="citation bad">[{children}]</span>;
            if (href === "#bad-place") return <span className="citation bad">{children}</span>;
            return (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {citations ? linkedCitations(text, citations) : text}
      </ReactMarkdown>
    </div>
  );
}
