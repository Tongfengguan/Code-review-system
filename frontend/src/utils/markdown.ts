import DOMPurify from "dompurify";
import katex from "katex";
import "katex/dist/katex.min.css";
import MarkdownIt from "markdown-it";

type StateBlock = Parameters<Parameters<MarkdownIt["block"]["ruler"]["after"]>[2]>[0];
type StateInline = Parameters<Parameters<MarkdownIt["inline"]["ruler"]["before"]>[2]>[0];

/**
 * 校验单美元符号 $...$ 的合法边界（遵循 Pandoc / KaTeX 通用规则，避免误伤金额与孤立 $）
 */
function isValidDollarDelim(
  state: StateInline,
  pos: number
): { canOpen: boolean; canClose: boolean } {
  const max = state.posMax;
  const prevChar = pos > 0 ? state.src.charCodeAt(pos - 1) : -1;
  const nextChar = pos + 1 <= max ? state.src.charCodeAt(pos + 1) : -1;

  let canOpen = true;
  let canClose = true;

  // 闭合 $ 前不可为空白，且后不可紧跟数字（防止 "$5 and $10" 被误判为公式）
  if (
    prevChar === 0x20 /* space */ ||
    prevChar === 0x09 /* tab */ ||
    (nextChar >= 0x30 && nextChar <= 0x39) /* 0-9 */
  ) {
    canClose = false;
  }

  // 开启 $ 后不可为空白
  if (nextChar === 0x20 /* space */ || nextChar === 0x09 /* tab */) {
    canOpen = false;
  }

  return { canOpen, canClose };
}

/**
 * 块级公式规则：支持 $$...$$ 与 \[...\]（单行或多行）
 */
function mathBlockRule(
  state: StateBlock,
  startLine: number,
  endLine: number,
  silent: boolean
): boolean {
  let pos = state.bMarks[startLine] + state.tShift[startLine];
  let max = state.eMarks[startLine];

  if (pos + 2 > max) {
    return false;
  }

  const openMarker = state.src.slice(pos, pos + 2);
  let closeMarker: string;
  if (openMarker === "$$") {
    closeMarker = "$$";
  } else if (openMarker === "\\[") {
    closeMarker = "\\]";
  } else {
    return false;
  }

  pos += 2;
  let firstLine = state.src.slice(pos, max);

  if (silent) {
    return true;
  }

  let found = false;
  let nextLine = startLine;
  let lastLine = "";

  if (firstLine.trim().endsWith(closeMarker)) {
    const trimmed = firstLine.trim();
    firstLine = trimmed.slice(0, -closeMarker.length);
    found = true;
  }

  while (!found) {
    nextLine += 1;
    if (nextLine >= endLine) {
      break;
    }

    pos = state.bMarks[nextLine] + state.tShift[nextLine];
    max = state.eMarks[nextLine];

    if (pos < max && state.tShift[nextLine] < state.blkIndent) {
      break;
    }

    const lineText = state.src.slice(pos, max);
    if (lineText.trim().endsWith(closeMarker)) {
      const lastPos = state.src.slice(0, max).lastIndexOf(closeMarker);
      lastLine = state.src.slice(pos, lastPos);
      found = true;
    }
  }

  if (!found) {
    return false;
  }

  state.line = nextLine + 1;

  const token = state.push("math_block", "math", 0);
  token.block = true;
  token.content =
    (firstLine && firstLine.trim() ? `${firstLine}\n` : "") +
    state.getLines(startLine + 1, nextLine, state.tShift[startLine], true) +
    (lastLine && lastLine.trim() ? lastLine : "");
  token.map = [startLine, state.line];
  token.markup = openMarker;
  return true;
}

/**
 * 行内 $...$ 与 $$...$$ 公式规则（位于 backticks 之后、emphasis 之前，保护代码与下标 _）
 */
function mathDollarInlineRule(state: StateInline, silent: boolean): boolean {
  const start = state.pos;
  const max = state.posMax;

  if (state.src.charCodeAt(start) !== 0x24 /* $ */) {
    return false;
  }

  // 检查是否为行内 $$...$$ 展示公式
  if (start + 1 < max && state.src.charCodeAt(start + 1) === 0x24 /* $ */) {
    let matchPos = start + 2;
    while (matchPos < max - 1) {
      if (
        state.src.charCodeAt(matchPos) === 0x24 &&
        state.src.charCodeAt(matchPos + 1) === 0x24
      ) {
        let backslashCount = 0;
        let check = matchPos - 1;
        while (check >= start + 2 && state.src.charCodeAt(check) === 0x5c) {
          backslashCount += 1;
          check -= 1;
        }
        if (backslashCount % 2 === 0) {
          const content = state.src.slice(start + 2, matchPos).trim();
          if (!content) {
            return false;
          }
          if (!silent) {
            const token = state.push("math_block_inline", "math", 0);
            token.markup = "$$";
            token.content = content;
          }
          state.pos = matchPos + 2;
          return true;
        }
      }
      matchPos += 1;
    }
    return false;
  }

  const openDelim = isValidDollarDelim(state, start);
  if (!openDelim.canOpen) {
    if (!silent) {
      state.pending += "$";
    }
    state.pos += 1;
    return true;
  }

  let matchPos = start + 1;
  while ((matchPos = state.src.indexOf("$", matchPos)) !== -1) {
    if (matchPos >= max) {
      break;
    }
    // 跳过被反斜杠转义的 \$
    let backslashes = 0;
    let check = matchPos - 1;
    while (check >= start + 1 && state.src.charCodeAt(check) === 0x5c) {
      backslashes += 1;
      check -= 1;
    }
    if (backslashes % 2 === 1) {
      matchPos += 1;
      continue;
    }

    const closeDelim = isValidDollarDelim(state, matchPos);
    if (closeDelim.canClose) {
      const content = state.src.slice(start + 1, matchPos);
      if (content.length > 0) {
        if (!silent) {
          const token = state.push("math_inline", "math", 0);
          token.markup = "$";
          token.content = content;
        }
        state.pos = matchPos + 1;
        return true;
      }
    }
    matchPos += 1;
  }

  if (!silent) {
    state.pending += "$";
  }
  state.pos += 1;
  return true;
}

/**
 * 行内 \(...\) 与 \[...\] 公式规则（位于 escape 之前，防止 \( 与 \[ 被转义吞掉）
 */
function mathParenInlineRule(state: StateInline, silent: boolean): boolean {
  const start = state.pos;
  const max = state.posMax;

  if (state.src.charCodeAt(start) !== 0x5c /* \ */ || start + 2 >= max) {
    return false;
  }

  const next = state.src.charCodeAt(start + 1);
  let closeMarker: string;
  let tokenType: "math_inline" | "math_block_inline";

  if (next === 0x28 /* ( */) {
    closeMarker = "\\)";
    tokenType = "math_inline";
  } else if (next === 0x5b /* [ */) {
    closeMarker = "\\]";
    tokenType = "math_block_inline";
  } else {
    return false;
  }

  const endPos = state.src.indexOf(closeMarker, start + 2);
  if (endPos === -1 || endPos >= max) {
    return false;
  }

  const content = state.src.slice(start + 2, endPos).trim();
  if (!content) {
    return false;
  }

  if (!silent) {
    const token = state.push(tokenType, "math", 0);
    token.markup = state.src.slice(start, start + 2);
    token.content = content;
  }
  state.pos = endPos + 2;
  return true;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function renderKatexSafe(latex: string, displayMode: boolean): string {
  try {
    return katex.renderToString(latex, {
      displayMode,
      output: "html",
      throwOnError: false,
      strict: false,
      trust: false,
      maxSize: 10,
      maxExpand: 1000,
    });
  } catch {
    return escapeHtml(latex);
  }
}

function externalLinkPlugin(markdown: MarkdownIt): void {
  const defaultRender =
    markdown.renderer.rules.link_open ??
    ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options));

  markdown.renderer.rules.link_open = (tokens, idx, options, env, self) => {
    const href = (tokens[idx].attrGet("href") ?? "").trim();
    if (/^\/\//.test(href)) {
      // 拦截协议相对外链，防止绕过安全属性直接跳离本站（M-19）
      tokens[idx].attrSet("href", "#");
    } else if (/^https?:\/\//i.test(href)) {
      tokens[idx].attrSet("target", "_blank");
      tokens[idx].attrSet("rel", "noopener noreferrer");
    }
    return defaultRender(tokens, idx, options, env, self);
  };
}

function katexMathPlugin(markdown: MarkdownIt): void {
  markdown.block.ruler.after("blockquote", "math_block", mathBlockRule, {
    alt: ["paragraph", "reference", "blockquote", "list"],
  });
  markdown.inline.ruler.before("escape", "math_paren_inline", mathParenInlineRule);
  markdown.inline.ruler.after("backticks", "math_dollar_inline", mathDollarInlineRule);

  markdown.renderer.rules.math_inline = (tokens, idx) =>
    renderKatexSafe(tokens[idx].content, false);

  markdown.renderer.rules.math_block_inline = (tokens, idx) =>
    `<div class="ec-katex-display">${renderKatexSafe(tokens[idx].content, true)}</div>`;

  markdown.renderer.rules.math_block = (tokens, idx) =>
    `<div class="ec-katex-display">${renderKatexSafe(tokens[idx].content, true)}</div>\n`;
}

/**
 * 安全 Markdown + KaTeX 渲染器（严防题面或 LLM 总结注入 <script> / onerror 等 XSS）
 * 遵循 GEMINI.md 第 7.3 节：
 * MarkdownIt({ html: false, linkify: true, breaks: true }) + KaTeX(trust: false, output: "html") + DOMPurify
 */
const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
})
  .use(katexMathPlugin)
  .use(externalLinkPlugin);

let domPurifyHookRegistered = false;
function ensureDomPurifyHooks(): void {
  if (domPurifyHookRegistered) return;
  domPurifyHookRegistered = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      const href = (node.getAttribute("href") ?? "").trim();
      if (/^\/\//.test(href)) {
        node.removeAttribute("href");
      }
      if (node.getAttribute("target") === "_blank" || /^https?:\/\//i.test(href)) {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
    }
  });
}

export function renderSafeMarkdown(source: string | null | undefined): string {
  if (!source) {
    return "";
  }
  ensureDomPurifyHooks();
  const rendered = md.render(source);
  return DOMPurify.sanitize(rendered, {
    USE_PROFILES: { html: true, svg: true },
    ADD_ATTR: ["target"],
    FORBID_TAGS: [
      "style",
      "script",
      "iframe",
      "object",
      "embed",
      "form",
      "input",
      "button",
      "textarea",
      "base",
      "meta",
    ],
  });
}
