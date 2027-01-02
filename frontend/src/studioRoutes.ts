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

const workbenchIds = ["novel", "materials", "production"] as const;
const isWorkbench = (value: string | undefined): value is WorkbenchId =>
  workbenchIds.some(id => id === value);

export function workbenchPath(id: WorkbenchId) {
  return `/studio/workbench/${id}`;
}

function linkedWorkbench(path: string) {
  const [, root, part, nested, extra] = path.split("/");
  if (root === "studio" && part === "workbench" && isWorkbench(nested) && !extra) return nested;
  if (isWorkbench(root) && !part) return root;
}

export function isStudioPath(path: string): boolean {
  return !linkedWorkbench(path);
}

export function workbenchAt(path: string): WorkbenchId {
  return linkedWorkbench(path) ?? "novel";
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
