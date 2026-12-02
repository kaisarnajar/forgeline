// Renders the model's answers as Markdown: headings, lists, tables, inline code
// and code blocks (with the language and a Copy button). react-markdown builds
// React elements and ignores raw HTML, so a reply can't inject markup.

import { ReactElement, ReactNode, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

// A fenced code block: a small header with the language and a Copy button.
function CodeBlock({ language, code }: { language: string; code: string }) {
  const [label, setLabel] = useState("Copy");

  // Copy the code, and say how it went for a moment. The browser can refuse
  // clipboard access (e.g. without permission), so a failure is shown too.
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setLabel("Copied");
    } catch {
      setLabel("Can't copy");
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

export default function Markdown({ text }: { text: string }) {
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
            return (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
