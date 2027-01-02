import { defineStore } from 'pinia'
import { computed, reactive, shallowRef } from 'vue'
import type {
  PromptTimelineData,
  SessionSnapshot,
  SourceSegment,
  WorkbenchEditState,
  WorkbenchId,
} from '@/api/workbench'

export type SelectedEntity =
  | { kind: 'project'; id: string }
  | { kind: 'asset'; id: string }
  | { kind: 'shot'; id: string }
  | { kind: 'audio'; id: string }

export interface WorkspaceDraft {
  activeProjectId: string
  projectTitle: string
  novelText: string
  productionIdea: string
  materialTopic: string
  directorBrief: string
  styleRoute: string
  aspect: '9:16' | '16:9' | '1:1'
  durationS: number
  environmentType: string
  refTemplateId: string
  previewUrl: string
  selectedFrame: number
  selectedShotId: string
  promptTimeline: PromptTimelineData | null
  editState: WorkbenchEditState | null
  segments: SourceSegment[]
  pickedSegmentIds: string[]
  subtitleText: string
  dirty: boolean
  saveLabel: string
}

const STORAGE_KEY = 'sv_vue_workbenches_v1'

function defaultWorkspace(wb: WorkbenchId): WorkspaceDraft {
  return {
    activeProjectId: '',
    projectTitle: '',
    novelText: '',
    productionIdea: '',
    materialTopic: '',
    directorBrief: '',
    styleRoute: wb === 'novel' ? 'realistic_cinema' : wb === 'production' ? 'realistic_cinema' : 'realistic_cinema',
    aspect: '16:9',
    durationS: 6,
    environmentType: '',
    refTemplateId: '',
    previewUrl: '',
    selectedFrame: 0,
    selectedShotId: '',
    promptTimeline: null,
    editState: null,
    segments: [],
    pickedSegmentIds: [],
    subtitleText: '',
    dirty: false,
    saveLabel: '未保存草稿',
  }
}

function loadPersisted(): Partial<Record<WorkbenchId, Partial<WorkspaceDraft>>> {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return raw ? (JSON.parse(raw) as Partial<Record<WorkbenchId, Partial<WorkspaceDraft>>>) : {}
  } catch {
    return {}
  }
}

export const useWorkbenchStore = defineStore('workbench', () => {
  const persisted = loadPersisted()

  const activeWorkbench = shallowRef<WorkbenchId>('novel')
  const workspaces = reactive<Record<WorkbenchId, WorkspaceDraft>>({
    novel: { ...defaultWorkspace('novel'), ...(persisted.novel ?? {}), promptTimeline: null, editState: null, segments: [], pickedSegmentIds: [] },
    production: { ...defaultWorkspace('production'), ...(persisted.production ?? {}), promptTimeline: null, editState: null, segments: [], pickedSegmentIds: [] },
    materials: { ...defaultWorkspace('materials'), ...(persisted.materials ?? {}), promptTimeline: null, editState: null, segments: [], pickedSegmentIds: [] },
  })

  const sessions = reactive<Partial<Record<WorkbenchId, SessionSnapshot>>>({})
  const leftCollapsed = shallowRef(false)
  const rightCollapsed = shallowRef(false)
  const bottomExpanded = shallowRef(false)
  const leftTab = shallowRef<'assets' | 'search' | 'references' | 'cast' | 'music' | 'history'>('assets')
  const selectedEntity = shallowRef<SelectedEntity>({ kind: 'project', id: '' })
  const activeJob = shallowRef<{ jobId: string; projectId: string; status: string; label: string } | null>(null)
  const statusMessage = shallowRef('')

  const current = computed(() => workspaces[activeWorkbench.value])

  const key = (wb: WorkbenchId, pid: string) => STORAGE_KEY + ':' + wb + ':' + pid
  function switchProject(wb: WorkbenchId, pid: string) {
    let saved: Partial<WorkspaceDraft> = {}
    try {
      saved = JSON.parse(localStorage.getItem(key(wb, pid)) || '{}')
    } catch { statusMessage.value = '读取本地草稿失败' }
    workspaces[wb] = { ...defaultWorkspace(wb), ...saved, activeProjectId: pid }
  }

  function persist() {
    if (typeof window === 'undefined') return
    try {
      const snap: Record<string, unknown> = {}
      for (const wb of ['novel', 'production', 'materials'] as WorkbenchId[]) {
        const w = workspaces[wb]
        snap[wb] = {
          activeProjectId: w.activeProjectId,
          projectTitle: w.projectTitle,
          novelText: w.novelText,
          productionIdea: w.productionIdea,
          materialTopic: w.materialTopic,
          directorBrief: w.directorBrief,
          styleRoute: w.styleRoute,
          aspect: w.aspect,
          durationS: w.durationS,
          environmentType: w.environmentType,
          refTemplateId: w.refTemplateId,
          subtitleText: w.subtitleText,
          dirty: w.dirty,
        }
        if (w.activeProjectId) localStorage.setItem(key(wb, w.activeProjectId), JSON.stringify(snap[wb]))
      }
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(snap))
    } catch {
      current.value.dirty = true
      current.value.saveLabel = '本地草稿保存失败，请复制正文备份'
      statusMessage.value = current.value.saveLabel
    }
  }

  function setActiveWorkbench(wb: WorkbenchId) {
    activeWorkbench.value = wb
    selectedEntity.value = { kind: 'project', id: workspaces[wb].activeProjectId }
  }

  function patchCurrent(patch: Partial<WorkspaceDraft>, markDirty = false) {
    const target = workspaces[activeWorkbench.value]
    Object.assign(target, patch)
    if (markDirty) {
      target.dirty = true
      target.saveLabel = '有未保存修改'
    }
    persist()
  }

  function markSaved(label = '已保存至服务端') {
    const target = workspaces[activeWorkbench.value]
    target.dirty = false
    target.saveLabel = label
    persist()
  }

  function setSession(wb: WorkbenchId, snap: SessionSnapshot) {
    sessions[wb] = snap
  }

  function resetWorkbench(wb: WorkbenchId, freshSession: SessionSnapshot) {
    sessions[wb] = freshSession
    workspaces[wb] = defaultWorkspace(wb)
    if (activeWorkbench.value === wb) {
      selectedEntity.value = { kind: 'project', id: '' }
      activeJob.value = null
      statusMessage.value = `已创建隔离会话 ${freshSession.session_id}，历史项目安全保留`
    }
    persist()
  }

  function selectEntity(entity: SelectedEntity) {
    selectedEntity.value = entity
    if (entity.kind === 'shot') {
      workspaces[activeWorkbench.value].selectedShotId = entity.id
    }
  }

  function hasTimelineData(wb: WorkbenchId = activeWorkbench.value): boolean {
    const w = workspaces[wb]
    return Boolean((w.promptTimeline?.state?.shots?.length ?? 0) > 0 || (w.editState?.clips?.length ?? 0) > 0)
  }

  return {
    activeWorkbench,
    workspaces,
    sessions,
    leftCollapsed,
    rightCollapsed,
    bottomExpanded,
    leftTab,
    selectedEntity,
    activeJob,
    statusMessage,
    current,
    setActiveWorkbench,
    switchProject,
    patchCurrent,
    markSaved,
    setSession,
    resetWorkbench,
    selectEntity,
    hasTimelineData,
    persist,
  }
})
