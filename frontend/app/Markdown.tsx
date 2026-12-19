// react-markdown builds React elements and ignores raw HTML, so a reply can't inject markup.

import { ReactElement, ReactNode, useState } from "react";
import ReactMarkdown, { defaultUrlTransform } from "react-markdown";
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

function remoteHost(src: string) {
  if (src.startsWith("data:") || src.startsWith("blob:")) return null;
  const base = typeof window === "undefined" ? "https://forgeline.local" : window.location.origin;
  try {
    const url = new URL(src, base);
    return url.origin === base ? null : url.host;
  } catch {
    return null;
  }
}

// A remote image in a reply could carry a secret to its server just by being shown, so it waits for a click.
function RemoteImage({ src, alt }: { src: string; alt?: string }) {
  const [shown, setShown] = useState(false);
  const host = remoteHost(src);

  if (shown) return <img src={src} alt={alt ?? ""} />;
  return (
    <button type="button" className="remote-image" onClick={() => setShown(true)}>
      Image from {host} · click to load
    </button>
  );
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
        urlTransform={(url, key) => (key === "src" && url.startsWith("data:image/") ? url : defaultUrlTransform(url))}
        components={{
          // A fenced block arrives as <pre><code class="language-x">...</code></pre>.
          pre({ children }) {
            const code = children as ReactElement<{ className?: string; children?: ReactNode }>;
            const language = /language-(\S+)/.exec(code.props.className ?? "")?.[1] ?? "";
            return <CodeBlock language={language} code={String(code.props.children ?? "").replace(/\n$/, "")} />;
          },
          img({ src, alt }) {
            const url = typeof src === "string" ? src : "";
            if (!url) return null;
            return remoteHost(url) ? <RemoteImage src={url} alt={alt} /> : <img src={url} alt={alt ?? ""} />;
          },
          a({ children, href }) {
            if (href?.startsWith("#cite-")) {
              return (
                <button type="button" className="citation" onClick={() => onCite?.(Number(href.slice(6)))}>
                  [{children}]
                </button>
              );
            }
            if (href === "#bad")
              return (
                <span className="citation bad" title="No source with this number">
                  [{children}]<sup> ?</sup>
                </span>
              );
            if (href === "#bad-place")
              return (
                <span className="citation bad" title="Not found in the sources">
                  {children}
                  <sup> ?</sup>
                </span>
              );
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
