import React, { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { EpisodeStudio } from "./components/EpisodeStudio";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchOnWindowFocus: false, staleTime: 15_000 },
  },
});

export function navigateApp(nextUrl: string) {
  const cur = window.location.pathname + window.location.search;
  if (nextUrl !== cur) {
    window.history.pushState(null, "", nextUrl);
    window.dispatchEvent(new Event("sv:navigate"));
  }
}

export const RootRouter: React.FC = () => {
  const [loc, setLoc] = useState(() => window.location.pathname + window.location.search);
  useEffect(() => {
    const sync = () => setLoc(window.location.pathname + window.location.search);
    window.addEventListener("popstate", sync);
    window.addEventListener("sv:navigate", sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener("sv:navigate", sync);
    };
  }, []);
  const pathname = loc.split("?")[0];
  const isStudio = pathname === "/" || pathname === "/studio" || pathname.startsWith("/studio/");
  return isStudio ? <EpisodeStudio /> : <App />;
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
