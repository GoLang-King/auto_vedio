import {vi,it,expect,beforeEach} from 'vitest'
import {createPinia,setActivePinia} from 'pinia'
import {useWorkbenchStore} from '@/features/workbench/useWorkbenchStore'
import {useWorkbenchSession} from '@/features/sessions/useWorkbenchSession'
import {workbenchApi, type WorkbenchProjectSummary} from '@/api/workbench'
vi.mock('@tanstack/vue-query',()=>({useQueryClient:()=>({invalidateQueries:vi.fn()})}))
beforeEach(()=>{localStorage.clear();setActivePinia(createPinia())})
it('isolates two novels and restores the original local draft',async()=>{
  const s=useWorkbenchStore()
  s.patchCurrent({activeProjectId:'A',novelText:'A_text'},true)
  vi.spyOn(workbenchApi,'getPromptTimeline').mockRejectedValue(new Error('no timeline'))
  vi.spyOn(workbenchApi,'getEdit').mockRejectedValue(new Error('no edit'))
  const open=(id:string)=>useWorkbenchSession().openProject({workbench:'novel',project_id:id,title:id} as WorkbenchProjectSummary)
  await open('B')
  expect(s.current.activeProjectId).toBe('B')
  expect(s.current.novelText).toBe('')
  await open('A')
  expect(s.current.novelText).toBe('A_text')
})
it('rejects a stale save after switching workbenches',async()=>{
  const s=useWorkbenchStore()
  s.patchCurrent({activeProjectId:'A'})
  vi.spyOn(workbenchApi,'putProject').mockResolvedValue({} as Awaited<ReturnType<typeof workbenchApi.putProject>>)
  const pending=useWorkbenchSession().ensureProject()
  s.setActiveWorkbench('materials')
  s.patchCurrent({activeProjectId:'B'})
  await expect(pending).rejects.toThrow('项目已切换')
  expect(s.current.activeProjectId).toBe('B')
})
