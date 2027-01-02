import { useQueryClient } from '@tanstack/vue-query'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import {
  workbenchApi,
  type PromptTimelineData,
  type WorkbenchId,
  type WorkbenchJob,
  type WorkbenchProjectSummary,
} from '@/api/workbench'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

// Monotonic request sequence prevents late A -> B responses from overwriting B
let openSeq = 0
let openController: AbortController | null = null

export function useWorkbenchSession() {
  const store = useWorkbenchStore()
  const queryClient = useQueryClient()

  function generatePid(wb: WorkbenchId): string {
    const raw = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID().replaceAll('-', '')
      : `${Date.now()}_${Math.random().toString(16).slice(2, 10)}`
    return `${wb}_${raw.slice(0, 16)}`
  }

  async function loadSession(wb: WorkbenchId) {
    try {
      const res = await workbenchApi.getSession(wb)
      store.setSession(wb, res.session)
    } catch {
      // session endpoint is optional during offline tests
    }
  }

  async function ensureProject(explicitTitle?: string): Promise<string> {
    const wb = store.activeWorkbench
    const cur = store.workspaces[wb]
    const pid = cur.activeProjectId || generatePid(wb)
    const title = (explicitTitle ?? (cur.projectTitle || cur.materialTopic || '未命名项目')).trim() || '未命名项目'

    await workbenchApi.putProject(pid, { workbench: wb, title })
    if (store.current !== cur || (cur.activeProjectId && cur.activeProjectId !== pid)) {
      throw new Error('项目已切换，忽略旧请求')
    }
    store.patchCurrent({ activeProjectId: pid, projectTitle: cur.projectTitle || title, saveLabel: '项目已同步' })
    store.selectEntity({ kind: 'project', id: pid })
    await queryClient.invalidateQueries({ queryKey: qk.wbProjects(wb) })
    if (store.current !== cur || cur.activeProjectId !== pid) throw new Error('项目已切换')
    return pid
  }

  async function openProject(summary: WorkbenchProjectSummary) {
    const wb = summary.workbench || store.activeWorkbench
    if (openController) openController.abort()
    const controller = new AbortController()
    openController = controller
    const seq = ++openSeq

    store.setActiveWorkbench(wb)
    const origin = store.current
    let timeline: PromptTimelineData | null = null
    try {
      timeline = await workbenchApi.getPromptTimeline(summary.project_id, controller.signal)
    } catch (err) {
      if (err instanceof ApiError && err.code === 'aborted') return
      if (!(err instanceof ApiError && err.status === 404)) {
        store.statusMessage = err instanceof Error ? err.message : '读取项目时间轴失败'
      }
    }

    if (seq !== openSeq || controller.signal.aborted || origin !== store.current) return

    let editState = null
    try {
      editState = await workbenchApi.getEdit(summary.project_id, controller.signal)
    } catch {
      editState = null
    }
    if (seq !== openSeq || controller.signal.aborted || origin !== store.current) return

    const layers = (timeline?.state?.layers ?? {}) as Record<string, Record<string, unknown>>
    const rawIntent = String(layers['1_user_intent']?.raw_intent ?? '')
    const firstShot = timeline?.state?.shots?.[0]?.shot_id ?? ''

    store.switchProject(wb, summary.project_id)
    const draft = store.current
    store.patchCurrent({
      activeProjectId: summary.project_id,
      projectTitle: summary.title || summary.project_id,
      ...(wb === 'novel' && !draft.dirty && rawIntent ? { novelText: rawIntent } : {}),
      ...(wb === 'production' && !draft.dirty && rawIntent ? { productionIdea: rawIntent } : {}),
      ...(wb === 'materials' ? { materialTopic: summary.title || summary.project_id } : {}),
      ...(summary.v152_route ? { styleRoute: summary.v152_route } : {}),
      previewUrl: summary.master_url || '',
      promptTimeline: timeline,
      editState,
      selectedShotId: firstShot,
      selectedFrame: 0,
      segments: [],
      pickedSegmentIds: [],
      dirty: draft.dirty,
      saveLabel: draft.dirty ? '已恢复本地草稿' : timeline ? '已从服务端恢复' : '已打开（无时间轴）',
    })

    if (timeline?.state?.shots?.length || editState?.clips?.length) {
      store.bottomExpanded = true
    } else {
      store.bottomExpanded = false
    }

    store.selectEntity(firstShot ? { kind: 'shot', id: firstShot } : { kind: 'project', id: summary.project_id })
    store.statusMessage = timeline
      ? `已恢复项目「${summary.title || summary.project_id}」（${timeline.state.shots.length} 镜）`
      : `已打开项目「${summary.title || summary.project_id}」（尚无时间轴，可继续上传或采用素材）`

    await Promise.all([
      queryClient.invalidateQueries({ queryKey: qk.wbAssets(summary.project_id) }),
      queryClient.invalidateQueries({ queryKey: qk.wbReferences(summary.project_id) }),
      queryClient.invalidateQueries({ queryKey: qk.wbTakes(summary.project_id) }),
    ])
  }

  async function waitJob(
    initialJob: WorkbenchJob,
    label: string,
    onProgress?: (j: WorkbenchJob) => void,
  ): Promise<Record<string, unknown> | undefined> {
    const target = store.current
    let cur = initialJob
    store.activeJob = { jobId: cur.job_id, projectId: cur.project_id, status: cur.status, label }

    while (['queued', 'waiting_resources', 'running'].includes(cur.status)) {
      onProgress?.(cur)
      store.activeJob = { jobId: cur.job_id, projectId: cur.project_id, status: cur.status, label }
      await new Promise((r) => window.setTimeout(r, 1400))
      cur = await workbenchApi.getJob(cur.project_id, cur.job_id)
      if (target !== store.current || store.activeJob?.jobId !== initialJob.job_id) {
        if (store.activeJob?.jobId === initialJob.job_id) store.activeJob = null
        throw new Error('任务上下文已变更，请回原项目查看结果')
      }
    }

    store.activeJob = null
    if (cur.status !== 'completed') {
      throw new Error(cur.error || `任务状态：${cur.status}`)
    }
    return cur.result
  }

  async function cancelActiveJob() {
    const j = store.activeJob
    if (!j) return
    try {
      await workbenchApi.cancelJob(j.projectId, j.jobId)
      store.statusMessage = `已发送取消指令至任务 ${j.jobId}`
    } catch (err) {
      store.statusMessage = err instanceof Error ? err.message : '取消任务失败'
    }
  }

  async function resetCurrentSession(wb: WorkbenchId) {
    const res = await workbenchApi.resetSession(wb)
    store.resetWorkbench(wb, res.session)
    await queryClient.invalidateQueries({ queryKey: qk.wbProjects(wb) })
  }

  return {
    loadSession,
    ensureProject,
    openProject,
    waitJob,
    cancelActiveJob,
    resetCurrentSession,
  }
}
