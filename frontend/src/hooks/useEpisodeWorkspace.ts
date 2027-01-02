import { useCallback, useEffect, useRef, useState } from "react";
import { HttpError, req } from "../api/client";

type Episode = { episode_id: string; optimistic_version?: number; [key: string]: any };
type Document = Record<string, any>;
type Job = {
  job_id: string; kind: string; status: string;
  result?: { incremental_proof?: Document; [key: string]: any }; error?: string;
};
type Details = { id: string; episode: Episode | null; dag: Document | null };
type JobUpdate = { id: string; job: Job };

const api = <T,>(path: string, signal?: AbortSignal) => req<T>(`/api/v16/${path}`, { signal });
const quote = encodeURIComponent;
const message = (error: unknown) => error instanceof Error ? error.message : "读取失败，请重试。";

export function useEpisodeWorkspace(id: string, diagnosticsOpen: boolean) {
  const route = useRef(id);
  route.current = id;
  const firstIndex = useRef(0);
  const version = useRef(0);
  const [index, setIndex] = useState<{ episodes: Episode[]; series: Document[]; enhancers: Document[] }>({
    episodes: [], series: [], enhancers: [],
  });
  const [details, setDetails] = useState<Details | null>(null);
  const [jobUpdate, setJobUpdate] = useState<JobUpdate | null>(null);
  const [systemHealth, setSystemHealth] = useState<Document | null>(null);
  const [healthError, setHealthError] = useState("");
  const [indexLoad, setIndexLoad] = useState({ busy: true, error: "" });
  const [episodeLoad, setEpisodeLoad] = useState({ id: "", busy: false, error: "" });
  const [reload, setReload] = useState(0);

  const readIndex = useCallback(async (signal?: AbortSignal) => {
    const seq = ++firstIndex.current;
    const [episodes, series, features] = await Promise.all([
      api<Episode[]>("episodes", signal), api<Document[]>("series", signal),
      api<{ enhancers?: Document[] } | Document[]>("enhancers", signal),
    ]);
    if (signal?.aborted || seq !== firstIndex.current) return;
    setIndex({
      episodes: Array.isArray(episodes) ? episodes : [],
      series: Array.isArray(series) ? series : [],
      enhancers: Array.isArray(features) ? features : features.enhancers || [],
    });
  }, []);

  const readDetails = useCallback(async (episodeId: string, signal?: AbortSignal) => {
    const seq = ++version.current;
    const path = `episodes/${quote(episodeId)}`;
    const [episode, dag] = await Promise.all([api<Episode>(path, signal), api<Document>(`${path}/dag`, signal)]);
    if (route.current !== episodeId || signal?.aborted || seq !== version.current) return;
    setDetails(previous => {
      if (previous?.id === episodeId && (previous.episode?.optimistic_version ?? 0) > (episode.optimistic_version ?? 0)) return previous;
      return { id: episodeId, episode, dag };
    });
  }, []);

  const refreshAll = async (episodeId = route.current) => {
    await Promise.all([readIndex(), episodeId ? readDetails(episodeId) : Promise.resolve()]);
  };

  useEffect(() => {
    const abort = new AbortController();
    setIndexLoad({ busy: true, error: "" });
    readIndex(abort.signal)
      .then(() => { if (!abort.signal.aborted) setIndexLoad({ busy: false, error: "" }); })
      .catch(error => { if (!abort.signal.aborted) setIndexLoad({ busy: false, error: message(error) }); });
    return () => abort.abort();
  }, [readIndex, reload]);

  useEffect(() => {
    if (!id) return;
    const abort = new AbortController();
    setEpisodeLoad({ id, busy: true, error: "" });
    readDetails(id, abort.signal)
      .then(() => { if (!abort.signal.aborted) setEpisodeLoad({ id, busy: false, error: "" }); })
      .catch(error => { if (!abort.signal.aborted) setEpisodeLoad({ id, busy: false, error: message(error) }); });
    return () => abort.abort();
  }, [id, readDetails, reload]);

  useEffect(() => {
    if (!diagnosticsOpen) return;
    const abort = new AbortController();
    setHealthError("");
    api<Document>("system/health", abort.signal)
      .then(value => { if (!abort.signal.aborted) setSystemHealth(value); })
      .catch(error => { if (!abort.signal.aborted) setHealthError(message(error)); });
    return () => abort.abort();
  }, [diagnosticsOpen, reload]);

  useEffect(() => {
    if (!id) return;
    const abort = new AbortController();
    const signal = abort.signal;
    const path = `episodes/${quote(id)}`;
    let completed = "";
    let activeFailures = 0;
    let timer: ReturnType<typeof setTimeout>;
    // Completion schedules the next poll, so slow requests can never overlap.
    const tick = async () => {
      try {
        const jobs = await api<Job[]>(`jobs?episode_id=${quote(id)}&limit=1`, signal);
        const listed = jobs[0];
        if (signal.aborted || route.current !== id || !listed || listed.job_id === completed) return;
        if (["running", "queued"].includes(listed.status)) {
          const dag = await api<Document>(`${path}/dag`, signal);
          if (signal.aborted || route.current !== id) return;
          setDetails(previous => ({ id, episode: previous?.id === id ? previous.episode : null, dag }));
          setJobUpdate({ id, job: listed });
        } else {
          const latest = await api<Job>(`jobs/${quote(listed.job_id)}`, signal);
          await readDetails(id, signal);
          if (signal.aborted || route.current !== id) return;
          completed = latest.job_id;
          setJobUpdate({ id, job: latest });
        }
        activeFailures = 0;
      } catch (error) {
        if (!signal.aborted && !(error instanceof HttpError && error.status === 404)) activeFailures++;
      } finally {
        if (!signal.aborted) timer = setTimeout(tick, Math.min(10_000, 2400 * (activeFailures + 1)));
      }
    };
    timer = setTimeout(tick, 2400);
    return () => { abort.abort(); clearTimeout(timer); };
  }, [id, readDetails]);

  const selected = details?.id === id ? details : null;
  return {
    ...index, ep: selected?.episode ?? null, dagInfo: selected?.dag ?? null,
    job: jobUpdate?.id === id ? jobUpdate.job : null,
    loading: indexLoad.busy || (Boolean(id) && (episodeLoad.id !== id || episodeLoad.busy)),
    loadError: (episodeLoad.id === id && episodeLoad.error) || indexLoad.error,
    systemHealth, setSystemHealth, healthError, refreshAll, retry: () => setReload(v => v + 1),
    setEp(episode: Episode) {
      if (route.current !== episode.episode_id) return;
      version.current++;
      setDetails(previous => ({ id: episode.episode_id, episode, dag: previous?.id === episode.episode_id ? previous.dag : null }));
    },
  };
}
