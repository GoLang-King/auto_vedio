import { afterEach, describe, expect, it, vi } from "vitest";
import { req, v16Req } from "./client";

afterEach(() => vi.unstubAllGlobals());

describe("统一 JSON 客户端", () => {
  it.each([200, 502])("用友好提示处理 HTTP %i 的 HTML，而不是透出解析器异常", async (status) => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>proxy failure</html>", { status })));
    const result = v16Req("episodes");
    await expect(result).rejects.toMatchObject({ status });
    await expect(result).rejects.not.toThrow(/Unexpected token|proxy failure/);
  });

  it("保留结构化业务错误，而不是错误地重试写操作", async () => {
    const fetch = vi.fn(async () => Response.json({ detail: [{ msg: "请选择有效的工作台" }] }, { status: 422 }));
    vi.stubGlobal("fetch", fetch);
    await expect(v16Req("intake", { body: "fixture" })).rejects.toThrow("请选择有效的工作台");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("不覆盖调用方的请求头", async () => {
    const fetch = vi.fn(async (_url: string, _init: RequestInit) => Response.json({ ok: true }));
    vi.stubGlobal("fetch", fetch);
    await req("/api/test", { method: "POST", body: "{}", headers: { "X-Case": "fixture" } });
    const headers = new Headers(fetch.mock.calls[0][1].headers);
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("X-Case")).toBe("fixture");
  });

  it("区分服务离线和取消", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("connection refused"); }));
    await expect(req("/api/test")).rejects.toMatchObject({ status: 0 });
    const controller = new AbortController();
    controller.abort();
    await expect(req("/api/test", { signal: controller.signal })).rejects.toThrow("connection refused");
  });
});
