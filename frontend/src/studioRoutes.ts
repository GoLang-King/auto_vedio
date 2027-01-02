import { useEffect, useState } from "react";
import type { WorkbenchId } from "./types/studio";

type StudioPage = "home" | "create" | "sequel" | "media" | "review" | "storyboard" | "timeline" | "workflow";
const episodePages: StudioPage[] = ["review", "storyboard", "timeline", "workflow", "media"];
const locationKey = () => window.location.pathname + window.location.search;

export function navigateApp(next: string) {
  if (next === locationKey()) return;
  window.history.pushState(null, "", next);
  window.dispatchEvent(new Event("sv:navigate"));
}

export function useStudioLocation() {
  const [location, setLocation] = useState(locationKey);
  useEffect(() => {
    const sync = () => setLocation(locationKey());
    window.addEventListener("popstate", sync);
    window.addEventListener("sv:navigate", sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener("sv:navigate", sync);
    };
  }, []);
  return location;
}

export function isStudioPath(path: string): boolean {
  return path === "/" || path === "/studio" || path.startsWith("/studio/");
}

export function workbenchAt(path: string): WorkbenchId {
  const segment = path.split("/")[1];
  return segment === "materials" || segment === "production" ? segment : "novel";
}

export function parseStudioRoute(path: string, search = ""): { page: StudioPage; episodeId: string; parentParam: string } {
  const [, studio, group, id, stage] = path.split("/");
  const route = (page: StudioPage, episodeId = "", parentParam = "") => ({ page, episodeId, parentParam });
  if (studio !== "studio") return route("home");
  if (group === "create") return route("create");
  if (group === "sequel") return route("sequel", "", new URLSearchParams(search).get("parent") || "");
  if (group === "media" || group === "references") return route("media");
  if (group === "episodes" && id) {
    try {
      const episodeId = decodeURIComponent(id);
      const page = episodePages.find(p => p === stage) || "review";
      return route(page, episodeId);
    } catch {
      return route("home");
    }
  }
  return route("home");
}

export type { StudioPage };
