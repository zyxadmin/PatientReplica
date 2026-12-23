export interface NavigationGroup {
  title: string
  items: { title: string; path?: string }[]
}

export const institutionsPath = '/medical-institutions'
export const odsPath = '/ods'
export const systemGroup = {
  title: '系统管理',
  items: [
    { title: '操作日志', path: '/operation-logs' },
    { title: '管理员管理', path: '/admin-users' },
    { title: '部门管理', path: '/departments' },
    { title: '角色管理', path: '/roles' },
  ],
}

export const sections: NavigationGroup[] = [
  {
    title: '数据中心',
    items: [
      { title: '医疗机构', path: institutionsPath },
      { title: '原始数据管理', path: odsPath },
      { title: '数据清洗' },
      { title: '数据集管理' },
    ],
  },
  {
    title: '模型中心',
    items: [
      { title: '模型训练', path: '/models/training' },
      { title: '模型评估', path: '/models/evaluation' },
      { title: '模型管理', path: '/models/management' },
    ],
  },
  {
    title: '知识库管理',
    items: [
      { title: '知识库列表', path: '/knowledge/bases' },
      { title: '文档入库与切片', path: '/knowledge/documents' },
      { title: '召回测试', path: '/knowledge/retrieval' },
    ],
  },
]

export const upcomingRoutes = sections.flatMap((group) =>
  group.items.flatMap((item) =>
    item.path && item.path !== institutionsPath && item.path !== odsPath
      ? [
          {
            path: item.path,
            component: () => import('@/views/ComingSoon.vue'),
            meta: { title: item.title, section: group.title },
          },
        ]
      : [],
  ),
)
