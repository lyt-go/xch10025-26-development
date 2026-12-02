import { computed, onMounted, ref, watch } from 'vue'

import {
  createEntry,
  downloadEntries,
  fetchReturnDetail,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

export const availableRoles = ['张凤龙', '李雪茹', '陈小东', '王国栋', '刘洋', '扎西', '夜班', '库岗', '晨班', '主管']

export const roleModules: Record<string, string[]> = {
  '张凤龙': ['species_register', 'tracking_device', 'location_record', 'migration_track', 'rescue_record', 'population_census', 'habitat_survey', 'annual_summary', 'data_analysis', 'equipment_mgmt', 'patrol_reservation', 'genetic_sample', 'public_education', 'cooperation_project', 'photo_archive', 'research_output'],
  '李雪茹': ['species_register', 'tracking_device', 'behavior_observe', 'population_census', 'habitat_survey', 'patrol_record', 'threat_assessment', 'genetic_sample', 'public_education', 'cooperation_project', 'research_output'],
  '陈小东': ['species_register', 'habitat_survey', 'population_census', 'patrol_record', 'threat_assessment', 'public_education', 'data_analysis', 'research_output'],
  '王国栋': ['species_register', 'tracking_device', 'migration_track', 'behavior_observe', 'habitat_survey', 'population_census', 'patrol_record', 'threat_assessment', 'public_education', 'photo_archive', 'research_output', 'cooperation_project', 'annual_summary', 'patrol_reservation'],
  '夜班': ['equipment_mgmt', 'patrol_reservation'],
  '库岗': ['equipment_mgmt', 'patrol_reservation'],
  '晨班': ['patrol_reservation', 'equipment_mgmt'],
  '主管': ['equipment_mgmt', 'patrol_reservation'],
}

// 各动作允许的角色身份（未声明的动作沿用模块访问权限）
const roleActionRules: Record<string, Record<string, string[]>> = {
  equipment_mgmt: {
    '申请待核补签': ['夜班'],
    '申请待核接管': ['库岗'],
    '登记接管回执': ['库岗'],
    '补交归还证据': ['夜班'],
    '提交实物补签': ['夜班', '库岗'],
  },
  patrol_reservation: {
    '退回处理': ['晨班'],
    '领用可用件': ['晨班'],
    '重试开巡': ['晨班'],
  },
}

// 动作可用状态范围（与后端 ACTION_SCOPES 对齐），未声明则按状态序向后推进
const actionStatusScopes: Record<string, Record<string, string[]>> = {
  equipment_mgmt: {
    '申请待核补签': ['已领用', '待核', '暂放'],
    '申请待核接管': ['已领用', '待核', '暂放'],
    '登记接管回执': ['待核', '暂放'],
    '补交归还证据': ['待核', '暂放'],
    '提交实物补签': ['待核', '暂放', '已领用'],
    '报修处理': ['在库', '已领用', '使用中', '待核', '暂放'],
  },
  patrol_reservation: {
    '退回处理': ['已预约', '凭据不足'],
    '领用可用件': ['已预约', '已退回'],
    '重试开巡': ['已退回', '已领用', '凭据不足'],
  },
}

// 需要随动作提交凭据/目标参数的动作
const evidenceActions = ['申请待核补签', '登记接管回执', '补交归还证据', '提交实物补签']
const evidenceLabels: Record<string, string> = {
  '申请待核补签': '归还证据（交接说明/凭据编号）',
  '登记接管回执': '当面实物签收的交接回执编号',
  '补交归还证据': '补交的归还证据内容',
  '提交实物补签': '实物补签凭据编号（可留空，默认取接管回执）',
}

const linkMap: Record<string, { module: string; label: string }[]> = {
  species_register: [
    { module: 'tracking_device', label: '追踪设备' },
    { module: 'location_record', label: '位置记录' },
    { module: 'migration_track', label: '迁徙路线' },
    { module: 'annual_summary', label: '年度总结' },
  ],
  tracking_device: [
    { module: 'species_register', label: '物种登记' },
    { module: 'location_record', label: '位置记录' },
    { module: 'migration_track', label: '迁徙路线' },
  ],
  location_record: [
    { module: 'tracking_device', label: '追踪设备' },
    { module: 'migration_track', label: '迁徙路线' },
    { module: 'data_analysis', label: '数据分析' },
  ],
  migration_track: [
    { module: 'location_record', label: '位置记录' },
    { module: 'annual_summary', label: '年度总结' },
    { module: 'data_analysis', label: '数据分析' },
  ],
  rescue_record: [
    { module: 'genetic_sample', label: '遗传样本' },
    { module: 'population_census', label: '种群普查' },
  ],
  genetic_sample: [
    { module: 'rescue_record', label: '救护记录' },
    { module: 'population_census', label: '种群普查' },
    { module: 'data_analysis', label: '数据分析' },
  ],
  patrol_record: [
    { module: 'threat_assessment', label: '威胁评估' },
    { module: 'public_education', label: '公众宣教' },
  ],
  equipment_mgmt: [
    { module: 'patrol_reservation', label: '巡护预约' },
  ],
  patrol_reservation: [
    { module: 'equipment_mgmt', label: '装备管理' },
  ],
  threat_assessment: [
    { module: 'patrol_record', label: '巡护记录' },
    { module: 'public_education', label: '公众宣教' },
  ],
  habitat_survey: [
    { module: 'population_census', label: '种群普查' },
    { module: 'data_analysis', label: '数据分析' },
  ],
  population_census: [
    { module: 'habitat_survey', label: '栖息地调查' },
    { module: 'data_analysis', label: '数据分析' },
    { module: 'annual_summary', label: '年度总结' },
  ],
  photo_archive: [
    { module: 'research_output', label: '研究成果' },
  ],
  research_output: [
    { module: 'photo_archive', label: '影像档案' },
    { module: 'annual_summary', label: '年度总结' },
    { module: 'cooperation_project', label: '合作项目' },
  ],
  cooperation_project: [
    { module: 'research_output', label: '研究成果' },
    { module: 'annual_summary', label: '年度总结' },
  ],
  data_analysis: [
    { module: 'behavior_observe', label: '行为观测' },
    { module: 'population_census', label: '种群普查' },
    { module: 'habitat_survey', label: '栖息地调查' },
  ],
  annual_summary: [
    { module: 'migration_track', label: '迁徙路线' },
    { module: 'population_census', label: '种群普查' },
    { module: 'research_output', label: '研究成果' },
  ],
}

const crossValidateFields: Record<string, { module: string; field: string }> = {
  '追踪设备.佩戴对象': { module: 'species_register', field: '物种名称' },
  '位置记录.设备编号': { module: 'tracking_device', field: '设备编号' },
  '遗传样本.来源个体': { module: 'rescue_record', field: '救护对象' },
  '种群普查.普查区域': { module: 'habitat_survey', field: '调查区域' },
  '种群普查.目标物种': { module: 'species_register', field: '物种名称' },
}

export function useWorkbench(moduleKey: () => string) {
  const meta = computed(() => moduleMeta(moduleKey()))
  const rows = ref<EntryRow[]>([])
  const total = ref(0)
  const errorMessage = ref('')
  const filters = ref<Record<string, string>>({})
  const filterFields = computed(() => meta.value.fields.slice(0, 3))
  const showCreate = ref(false)
  const creating = ref(false)
  const createValues = ref<Record<string, string>>({})
  const createWarnings = ref<Record<string, string>>({})
  const expandedRow = ref<EntryRow | null>(null)
  const currentRole = ref('')

  const canCreate = computed(() => {
    if (!currentRole.value) return true
    return (roleModules[currentRole.value] || []).includes(moduleKey())
  })

  const crossRefs = computed(() => linkMap[moduleKey()] || [])

  const stats = computed(() => [
    { label: meta.value.metrics[0], value: total.value },
    { label: meta.value.metrics[1], value: rows.value.filter((row) => row.status === meta.value.statuses[1]).length },
    {
      label: meta.value.metrics[2],
      value: rows.value.filter((row) => row.status === meta.value.statuses[0]).length,
    },
  ])

  const statusSummary = computed(() =>
    meta.value.statuses.map((status) => ({
      status,
      count: rows.value.filter((row) => String(row.status) === status).length,
    })),
  )

  function getRowRefs(row: EntryRow): { module: string; id: number; status: string }[] {
    const refs: { module: string; id: number; status: string }[] = []
    const crossMap = crossRefs.value
    if (!crossMap.length) return refs
    for (const link of crossMap) {
      const val = String(row[meta.value.fields[0]] ?? '')
      const matching = rows.value.filter((r) =>
        Object.values(r).some((v) => String(v).includes(val))
      )
      if (matching.length && matching[0].id !== row.id) {
        refs.push({
          module: link.label,
          id: Number(matching[0].id),
          status: String(matching[0].status),
        })
      }
    }
    return refs
  }

  function toggleRowRefs(row: EntryRow) {
    expandedRow.value = expandedRow.value?.id === row.id ? null : row
  }

  function getAvailableActions(row: EntryRow): string[] {
    const current = String(row.status)
    const allActions = meta.value.actions
    const targets = meta.value.actionTargets
    const scopes = actionStatusScopes[moduleKey()]
    return allActions.filter((action) => {
      if (scopes && scopes[action]) return scopes[action].includes(current)
      const target = targets[action]
      if (!target) return false
      const targetIndex = meta.value.statuses.indexOf(target)
      const currentIndex = meta.value.statuses.indexOf(current)
      if (currentIndex < 0) return true
      return targetIndex > currentIndex || action.includes('退回') || action.includes('重查') || action.includes('更新')
    })
  }

  function isWarnAction(action: string): boolean {
    return action.includes('退回') || action.includes('报修') || action.includes('重查')
  }

  function isActionDisabled(action: string, _row: EntryRow): boolean {
    const role = currentRole.value
    if (role && !(roleModules[role] || []).includes(moduleKey())) return true
    const allowed = roleActionRules[moduleKey()]?.[action]
    if (allowed) return !role || !allowed.includes(role)
    return false
  }

  function onFieldChange(field: string) {
    createWarnings.value[field] = ''
    const key = `${meta.value.name}.${field}`
    const ref = crossValidateFields[key]
    if (!ref) return
    createWarnings.value[field] = `关联模块：${ref.module}(${ref.field})`
  }

  let requestNumber = 0

  async function reload() {
    const current = ++requestNumber
    errorMessage.value = ''
    try {
      const payload = await listEntries(meta.value.key, filters.value)
      if (current !== requestNumber) return
      rows.value = payload.items
      total.value = payload.total
    } catch (error) {
      if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
    }
  }

  function resetFilters() {
    filters.value = {}
    void reload()
  }

  async function exportRows() {
    errorMessage.value = ''
    try {
      await downloadEntries(meta.value.key, filters.value)
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '导出失败'
    }
  }

  function openCreate() {
    if (!canCreate.value) {
      errorMessage.value = `当前角色「${currentRole.value}」无权登记${meta.value.name}数据`
      return
    }
    createValues.value = Object.fromEntries(meta.value.fields.map((field) => [field, '']))
    createWarnings.value = {}
    errorMessage.value = ''
    showCreate.value = true
  }

  async function submitCreate() {
    creating.value = true
    errorMessage.value = ''
    try {
      const result = await createEntry(meta.value.key, createValues.value)
      if (!result.ok) throw new Error(result.message)
      showCreate.value = false
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '登记失败'
    } finally {
      creating.value = false
    }
  }

  async function runAction(action: string, row: EntryRow) {
    errorMessage.value = ''
    const options: { operator?: string; evidence?: string; target?: string } = {}
    if (currentRole.value) options.operator = currentRole.value
    if (evidenceActions.includes(action)) {
      const label = evidenceLabels[action] ?? '凭据'
      const evidence = window.prompt(`请填写${label}：`)
      if (evidence === null) return
      if (evidence.trim()) options.evidence = evidence.trim()
      else if (action !== '提交实物补签') {
        errorMessage.value = `${action}必须随附凭据`
        return
      }
    }
    if (action === '领用可用件') {
      const target = window.prompt('请输入要领用的装备名称（默认取预约装备）：', String(row['预约装备'] ?? ''))
      if (target === null) return
      if (target.trim()) options.target = target.trim()
    }
    try {
      const result = await applyAction(meta.value.key, Number(row.id), action, options)
      if (!result.ok) throw new Error(result.message)
      await reload()
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '操作失败'
    }
  }

  // ── 装备归还详情页：核对凭据、实际保管责任与可补签角色 ──
  const returnDetail = ref<Record<string, unknown> | null>(null)
  const detailLoading = ref(false)

  async function openReturnDetail(row: EntryRow) {
    detailLoading.value = true
    errorMessage.value = ''
    try {
      returnDetail.value = await fetchReturnDetail(Number(row.id))
    } catch (error) {
      errorMessage.value = error instanceof Error ? error.message : '归还详情读取失败'
    } finally {
      detailLoading.value = false
    }
  }

  function closeReturnDetail() {
    returnDetail.value = null
  }

  onMounted(reload)
  watch(moduleKey, reload)

  return {
    meta,
    rows,
    total,
    errorMessage,
    filters,
    filterFields,
    showCreate,
    creating,
    createValues,
    createWarnings,
    expandedRow,
    currentRole,
    canCreate,
    crossRefs,
    stats,
    statusSummary,
    getRowRefs,
    toggleRowRefs,
    getAvailableActions,
    isWarnAction,
    isActionDisabled,
    onFieldChange,
    resetFilters,
    exportRows,
    openCreate,
    submitCreate,
    runAction,
    reload,
    returnDetail,
    detailLoading,
    openReturnDetail,
    closeReturnDetail,
  }
}