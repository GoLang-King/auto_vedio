import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEpisodeWorkspace } from "./useEpisodeWorkspace";

const reply = (data: unknown) => new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("episode workspace", () => {
  it("ignores a delayed previous episode and avoids reading the index on each episode switch", async () => {
    let finish!: (response: Response) => void;
    const fetcher = vi.fn((url: string) => {
      if (url.endsWith("/episodes/old")) return new Promise<Response>(r => { finish = r; });
      if (url.endsWith("/episodes/new")) return Promise.resolve(reply({ episode_id: "new", optimistic_version: 2 }));
      if (url.endsWith("/dag")) return Promise.resolve(reply({ latest_run: null }));
      return Promise.resolve(reply([]));
    });
    vi.stubGlobal("fetch", fetcher);
    const { result, rerender } = renderHook(({ id }) => useEpisodeWorkspace(id, false), { initialProps: { id: "old" } });
    await waitFor(() => expect(fetcher).toHaveBeenCalledWith("/api/v16/episodes/old", expect.anything()));
    rerender({ id: "new" });
    await waitFor(() => expect(result.current.ep?.episode_id).toBe("new"));
    await act(async () => finish(reply({ episode_id: "old" })));
    expect(result.current.ep?.episode_id).toBe("new");
    expect(fetcher.mock.calls.filter(([path]) => path === "/api/v16/episodes")).toHaveLength(1);
    expect(fetcher.mock.calls.some(([path]) => path.endsWith("/system/health"))).toBe(false);
  });

  it("waits for a slow job poll before scheduling another, and aborts when leaving", async () => {
    vi.useFakeTimers();
    let pollSignal: AbortSignal | undefined;
    let pollRequests = 0;
    vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit) => {
      if (url.startsWith("/api/v16/jobs?")) {
        pollRequests++;
        pollSignal = init.signal ?? undefined;
        return new Promise<Response>(() => {});
      }
      if (url.endsWith("/episodes/clip")) return Promise.resolve(reply({ episode_id: "clip" }));
      return Promise.resolve(reply([]));
    }));
    const hook = renderHook(() => useEpisodeWorkspace("clip", false));
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(pollRequests).toBe(1);
    hook.unmount();
    expect(pollSignal?.aborted).toBe(true);
  });

  it("reads expensive service diagnostics only when the panel is opened", async () => {
    const fetcher = vi.fn((url: string) => Promise.resolve(reply(url.endsWith("/system/health") ? { services: { active: true } } : [])));
    vi.stubGlobal("fetch", fetcher);
    const { result, rerender } = renderHook(({ open }) => useEpisodeWorkspace("", open), { initialProps: { open: false } });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(fetcher.mock.calls.some(([url]) => url.includes("/system/health"))).toBe(false);
    rerender({ open: true });
    await waitFor(() => expect(result.current.systemHealth).toEqual({ services: { active: true } }));
  });
});
