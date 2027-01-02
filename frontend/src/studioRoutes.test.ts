import { describe, expect, it } from "vitest";
import { isStudioPath, parseStudioRoute, workbenchAt, workbenchPath } from "./studioRoutes";

describe("工作室和兼容入口路由", () => {
  it("分页工作室与旧工作台不互相抢占", () => {
    expect(isStudioPath("/studio/create")).toBe(true);
    expect(isStudioPath("/production")).toBe(false);
    expect(workbenchAt("/production/")).toBe("production");
    expect(workbenchAt("/materials-old")).toBe("novel");
    for (const kind of ["novel", "materials", "production"] as const) {
      expect(isStudioPath(workbenchPath(kind))).toBe(false);
      expect(workbenchAt(workbenchPath(kind))).toBe(kind);
      expect(workbenchAt(`/${kind}`)).toBe(kind);
    }
    expect(isStudioPath("/studio/workbench/unknown")).toBe(true);
  });
  it("保留续集参数和剧集深链接", () => {
    expect(parseStudioRoute("/studio/sequel", "?parent=episode_01").parentParam).toBe("episode_01");
    expect(parseStudioRoute("/studio/episodes/episode_01/storyboard")).toMatchObject({
      episodeId: "episode_01", page: "storyboard",
    });
  });
  it("损坏的书签不会抛出 URIError", () => {
    expect(parseStudioRoute("/studio/episodes/%NO/review").page).toBe("home");
  });
});
