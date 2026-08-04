/**
 * RTVI 请求 typed wrapper。
 *
 * 包裹官方 client-js `client.sendClientRequest(msgType, data, timeout): Promise<unknown>`，
 * 给出泛型返回，消灭各 hook 的 `as any`。模块级函数（泛型稳定，不依赖 useCallback）。
 *
 * client 用结构类型（只需 sendClientRequest），与 client-react 的 usePipecatClient 返回值兼容。
 *
 * 用法：
 *   const resp = await rtviRequest<ListSessionsResponse>(client, 'list_sessions', {}, 5000);
 */

/** 结构类型：任何带 sendClientRequest 的 client（client-react usePipecatClient 返回值即满足）。*/
interface RtviClient {
  sendClientRequest: (type: string, data: unknown, timeout?: number) => Promise<unknown>;
}

export async function rtviRequest<T>(
  client: RtviClient,
  type: string,
  data: unknown = {},
  timeout?: number,
): Promise<T> {
  // 官方 API：sendClientRequest(msgType, data, timeout) -> Promise<unknown>
  return (await client.sendClientRequest(type, data, timeout)) as T;
}
