/**
 * 共享工具函数（单一来源，消除各 hook 的重复 errToString）。
 */

/** 把任意错误转成可读字符串（含 RTVI 错误响应的 data.error 提取）。*/
export function errToString(err: unknown): string {
  if (err instanceof Error) return err.message;
  if (typeof err === 'string') return err;
  if (err && typeof err === 'object') {
    const anyErr = err as { data?: { error?: unknown }; error?: unknown };
    if (anyErr.data?.error) return String(anyErr.data.error);
    if (anyErr.error) return String(anyErr.error);
  }
  return String(err);
}

/**
 * 去除 CJK 汉字及中文/全角标点相邻的多余空格。
 * Gemini Live 转写会在中文之间插入空格（"你 好 ，"），显示前清掉。
 * 覆盖：CJK 统一汉字(U+4E00-9FFF) + CJK 标点(U+3000-303F) + 全角(U+FF00-FFEF)。
 */
const CJK_SPACES_RE =
  new RegExp('\\s+(?=[\\u4e00-\\u9fff\\u3000-\\u303f\\uff00-\\uffef])|(?<=[\\u4e00-\\u9fff\\u3000-\\u303f\\uff00-\\uffef])\\s+', 'g');

export function stripCjkSpaces(text: string): string {
  return text.replace(CJK_SPACES_RE, '');
}
