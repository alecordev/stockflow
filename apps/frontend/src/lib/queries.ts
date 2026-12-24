"use client";

import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, isActive, urls, type CausesQuery, type Definition, type LiveRequest, type ModelDetail, type Run, type RunRequest, type SourceDocument, type StoryBody, type TippingQuery } from "./api";

export const keys = {
  models: ["models"] as const,
  model: (id: string) => ["models", id] as const,
  graph: (id: string) => ["models", id, "graph"] as const,
  equations: (id: string) => ["models", id, "equations"] as const,
  equilibria: (id: string, overrides: object) => ["models", id, "equilibria", overrides] as const,
  tipping: (id: string, query: TippingQuery) => ["models", id, "tipping", query] as const,
  stories: ["stories"] as const,
  story: (id: string) => ["stories", id] as const,
  versions: (id: string) => ["models", id, "versions"] as const,
  version: (id: string, number: number) => ["models", id, "versions", number] as const,
  runs: ["runs"] as const,
  modelRuns: (id: string) => ["runs", "of", id] as const,
  run: (id: string) => ["run", id] as const,
  results: (id: string) => ["run", id, "results"] as const,
  runSource: (id: string) => ["run", id, "source"] as const,
  loops: (id: string, dataset: string) => ["run", id, "loops", dataset] as const,
  causes: (id: string, query: CausesQuery) => ["run", id, "causes", query] as const,
};

export const useModels = () => useQuery({ queryKey: keys.models, queryFn: ({ signal }) => api.listModels(signal) });

export const useModel = (id: string) =>
  useQuery({ queryKey: keys.model(id), queryFn: ({ signal }) => api.getModel(id, signal) });

export const useGraph = (id: string, enabled = true) =>
  useQuery({
    queryKey: keys.graph(id),
    queryFn: ({ signal }) => api.getGraph(id, signal),
    enabled,
    staleTime: 5 * 60_000,
  });

/** What the server can do depends on its installation, so it is asked once. */
export const useDocumentFormats = () =>
  useQuery({
    queryKey: ["readiness"],
    queryFn: ({ signal }) => api.getReadiness(signal),
    staleTime: Infinity,
    retry: false,
    select: (state) => state.documents,
  });

/** Tipping points take seconds, so they are computed only once a query is given. */
export const useTipping = (id: string, query: TippingQuery | null) =>
  useQuery({
    queryKey: keys.tipping(id, query ?? { parameter: "", from: 0, to: 0 }),
    queryFn: ({ signal }) => api.getTipping(id, query!, signal),
    enabled: query !== null,
    staleTime: 5 * 60_000,
    retry: false,
  });

export const useStories = () => useQuery({ queryKey: keys.stories, queryFn: ({ signal }) => api.listStories(signal) });

export const useStory = (id: string) => useQuery({ queryKey: keys.story(id), queryFn: ({ signal }) => api.getStory(id, signal) });

/** Creates a story without `id`, else replaces it. */
export function useSaveStory() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, story }: { id?: string; story: StoryBody }) => (id ? api.updateStory(id, story) : api.createStory(story)),
    onSuccess: (story) => {
      client.setQueryData(keys.story(story.id), story);
      void client.invalidateQueries({ queryKey: keys.stories, exact: true });
    },
  });
}

export function useDeleteStory() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.deleteStory,
    onSuccess: () => client.invalidateQueries({ queryKey: keys.stories }),
  });
}

const pollRuns = (runs: Run[] | undefined) => (runs?.some(isActive) ? 1500 : 15_000);

export const useRuns = () =>
  useQuery({
    queryKey: keys.runs,
    queryFn: ({ signal }) => api.listRuns({ limit: 100 }, signal),
    refetchInterval: (query) => pollRuns(query.state.data),
  });

export const useModelRuns = (modelId: string) =>
  useQuery({
    queryKey: keys.modelRuns(modelId),
    queryFn: ({ signal }) => api.listRuns({ modelId, limit: 20 }, signal),
    refetchInterval: (query) => pollRuns(query.state.data),
  });

/**
 * One run, kept current by server-sent events while it is active. If the stream fails the
 * query polls instead, so progress keeps moving behind proxies that block event streams.
 */
export function useRun(id: string) {
  const client = useQueryClient();
  const [streaming, setStreaming] = useState(false);
  const query = useQuery({
    queryKey: keys.run(id),
    queryFn: ({ signal }) => api.getRun(id, signal),
    refetchInterval: ({ state }) => (state.data && isActive(state.data) && !streaming ? 1000 : false),
  });
  const active = query.data ? isActive(query.data) : false;

  useEffect(() => {
    if (!active) return;
    const events = new EventSource(urls.runEvents(id));
    events.addEventListener("open", () => setStreaming(true));
    events.addEventListener("run", (event) => {
      const run = JSON.parse(event.data as string) as Run;
      client.setQueryData(keys.run(id), run);
      if (isActive(run)) return;
      events.close();
      void client.invalidateQueries({ queryKey: keys.runs });
    });
    events.addEventListener("error", () => {
      events.close();
      setStreaming(false);
    });
    return () => {
      events.close();
      setStreaming(false);
    };
  }, [active, client, id]);

  return query;
}

export const useResults = (id: string, enabled: boolean) =>
  useQuery({
    queryKey: keys.results(id),
    queryFn: ({ signal }) => api.getResults(id, signal),
    enabled,
    staleTime: Infinity,
  });

/** Several finished runs at once, for the comparison. */
export const useManyRuns = (ids: readonly string[]) =>
  useQueries({
    queries: ids.map((id) => ({ queryKey: keys.run(id), queryFn: ({ signal }: { signal: AbortSignal }) => api.getRun(id, signal) })),
  });
export const useManyResults = (ids: readonly string[]) =>
  useQueries({
    queries: ids.map((id) => ({
      queryKey: keys.results(id),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.getResults(id, signal),
      staleTime: Infinity,
    })),
  });

export const useRunSource = (id: string, enabled = true) =>
  useQuery({ queryKey: keys.runSource(id), queryFn: ({ signal }) => api.getRunSource(id, signal), enabled, staleTime: Infinity });

export const useLoops = (id: string, dataset: string) =>
  useQuery({ queryKey: keys.loops(id, dataset), queryFn: ({ signal }) => api.getLoops(id, dataset, signal), staleTime: Infinity });

export const useCauses = (id: string, query: CausesQuery | null) =>
  useQuery({
    queryKey: keys.causes(id, query ?? { variable: "", from: 0, to: 0 }),
    queryFn: ({ signal }) => api.getCauses(id, query!, signal),
    enabled: query !== null,
    staleTime: Infinity,
    placeholderData: keepPreviousData,
  });

export const useEquations = (id: string, enabled: boolean) =>
  useQuery({
    queryKey: keys.equations(id),
    queryFn: ({ signal }) => api.getEquations(id, signal),
    enabled,
    staleTime: 5 * 60_000,
  });

export const useEquilibria = (id: string, overrides: Record<string, number>, enabled: boolean) =>
  useQuery({
    queryKey: keys.equilibria(id, overrides),
    queryFn: ({ signal }) => api.getEquilibria(id, overrides, signal),
    enabled,
    staleTime: 5 * 60_000,
  });

export const useVersions = (id: string, enabled = true) =>
  useQuery({ queryKey: keys.versions(id), queryFn: ({ signal }) => api.listVersions(id, signal), enabled });

export const useVersion = (id: string, number: number | null) =>
  useQuery({
    queryKey: keys.version(id, number ?? 0),
    queryFn: ({ signal }) => api.getVersion(id, number!, signal),
    enabled: number !== null,
    staleTime: Infinity,
  });

export type LiveAnswer = { result: Awaited<ReturnType<typeof api.runLive>>; duration: number };

/** A simulation that is not stored. A newer request cancels the one before; its curve stays until then. */
export const useLive = (request: LiveRequest | null) =>
  useQuery({
    queryKey: ["live", request],
    queryFn: async ({ signal }): Promise<LiveAnswer> => {
      const began = performance.now();
      return { result: await api.runLive(request!, signal), duration: performance.now() - began };
    },
    enabled: request !== null,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
  });

export function useCreateRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (request: RunRequest) => api.createRun(request),
    onSuccess: (run) => {
      client.setQueryData(keys.run(run.id), run);
      void client.invalidateQueries({ queryKey: keys.runs });
    },
  });
}

export function useCancelRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.cancelRun,
    onSuccess: (run) => {
      client.setQueryData(keys.run(run.id), run);
      void client.invalidateQueries({ queryKey: keys.runs });
    },
  });
}

export function useDeleteRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.deleteRun,
    onSuccess: () => client.invalidateQueries({ queryKey: keys.runs }),
  });
}

export function useCreateModel() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (doc: SourceDocument) => api.createModel(doc),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.models }),
  });
}

export function useUpdateModel(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (doc: SourceDocument) => api.updateModel(id, doc),
    onSuccess: (model) => {
      client.setQueryData(keys.model(id), model);
      refreshModel(client, id);
    },
  });
}

/** Writes a changed definition into the text of a model. An example is not changed: the result is a copy. */
export function useSaveDefinition(model: ModelDetail) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (definition: Definition) => {
      const patched = await api.patchModel({ source: model.source, format: model.format }, definition);
      return model.builtin ? api.createModel(patched) : api.updateModel(model.id, patched);
    },
    onSuccess: (saved) => {
      client.setQueryData(keys.model(saved.id), saved);
      refreshModel(client, saved.id);
    },
  });
}

/** Everything that the server derives from the text of a model. */
function refreshModel(client: QueryClient, id: string): void {
  for (const queryKey of [keys.graph(id), keys.equations(id), ["models", id, "equilibria"], ["models", id, "tipping"], keys.versions(id)]) {
    void client.invalidateQueries({ queryKey });
  }
  void client.invalidateQueries({ queryKey: keys.models, exact: true });
}

export function useRestoreVersion(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (number: number) => api.restoreVersion(id, number),
    onSuccess: (model) => {
      client.setQueryData(keys.model(id), model);
      refreshModel(client, id);
    },
  });
}

export function useDuplicateModel() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.duplicateModel,
    onSuccess: () => client.invalidateQueries({ queryKey: keys.models, exact: true }),
  });
}

export function useDeleteModel() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.deleteModel,
    onSuccess: async (_, id) => {
      void client.invalidateQueries({ queryKey: keys.runs });
      // The list goes first: its card still watches the graph of the deleted model.
      await client.invalidateQueries({ queryKey: keys.models, exact: true });
      client.removeQueries({ queryKey: keys.model(id) });
    },
  });
}
