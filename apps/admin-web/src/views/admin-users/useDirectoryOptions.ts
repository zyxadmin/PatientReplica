import { onMounted, ref } from 'vue'
import { options, type Department, type Role } from '@/api/directory'
import { useAdminRead } from '@/composables/useAdminRead'
export function useDirectoryOptions() {
  const departments = ref<Department[]>([]),
    roles = ref<Role[]>([])
  const { run, loading, error } = useAdminRead()
  function loadOptions() {
    void run(
      (signal) => Promise.all([options('departments', signal), options('roles', signal)]),
      ([groups, jobs]) => {
        departments.value = groups
        roles.value = jobs
      },
    )
  }
  onMounted(loadOptions)
  return { departments, roles, loading, error, loadOptions }
}
export function display(item: { name: string; status: number }) {
  return item.name + (item.status ? '' : '（停用）')
}
