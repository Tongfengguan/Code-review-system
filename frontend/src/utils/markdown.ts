import DOMPurify from "dompurify";
import MarkdownIt from "markdown-it";

/**
 * 安全 Markdown 渲染器（严防题面或 LLM 总结注入 <script> / onerror 等 XSS）
 * 严格遵循 GEMINI.md 第 7.3 节：
 * MarkdownIt({ html: false, linkify: true, breaks: true }) + DOMPurify.sanitize(..., { USE_PROFILES: { html: true } })
 */
const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
});

export function renderSafeMarkdown(source: string | null | undefined): string {
  if (!source) {
    return "";
  }
  const rendered = md.render(source);
  return DOMPurify.sanitize(rendered, {
    USE_PROFILES: { html: true },
  });
}
