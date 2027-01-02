import { apiRequest } from './http'
import type { ClassicTask, HealthResponse } from './schemas'

export const systemApi = {
  health: (signal?: AbortSignal) =>
    apiRequest<HealthResponse>('/api/health', { signal }),

  resources: (signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>('/api/resources', { signal }),

  inferenceStatus: (signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>('/api/inference/status', { signal }),

  listClassicTasks: (signal?: AbortSignal) =>
    apiRequest<ClassicTask[]>('/api/tasks', { signal }),
}
