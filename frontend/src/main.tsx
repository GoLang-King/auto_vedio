import { isStudioPath, useStudioLocation } from "./studioRoutes";
import React, { lazy, Suspense } from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { WorkspaceErrorBoundary } from "./components/WorkspaceErrorBoundary";
import "./index.css";

const LegacyWorkbench = lazy(() => import("./App"));
const EpisodeStudio = lazy(() => import("./components/EpisodeStudio").then(m => ({ default: m.EpisodeStudio })));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchOnWindowFocus: false, staleTime: 15_000 },
  },
});

export const RootRouter: React.FC = () => {
  const pathname = useStudioLocation().split("?")[0];
  const isStudio = isStudioPath(pathname);
  return (
    <WorkspaceErrorBoundary>
      <Suspense fallback={<main role="status" className="p-6 text-studio-text">正在加载工作台…</main>}>
        {isStudio ? <EpisodeStudio /> : <LegacyWorkbench />}
      </Suspense>
    </WorkspaceErrorBoundary>
  );
};

const rootEl = document.getElementById("root");
if (rootEl) {
  ReactDOM.createRoot(rootEl).render(
    <React.StrictMode>
      <QueryClientProvider client={queryClient}>
        <RootRouter />
      </QueryClientProvider>
    </React.StrictMode>,
  );
}
