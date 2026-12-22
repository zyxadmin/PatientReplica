import { mockMode } from './index'

export const previewVoid = mockMode && import.meta.env.VITE_ODS_MOCK_VOID === 'true'
export const enabled = {
  file: mockMode ? previewVoid : import.meta.env.VITE_ODS_VOID_FILE === 'true',
  batch: mockMode ? previewVoid : import.meta.env.VITE_ODS_VOID_BATCH === 'true',
  retry: !mockMode && import.meta.env.VITE_ODS_RETRY_FAILED_ROWS === 'true',
  rescan: !mockMode && import.meta.env.VITE_ODS_RESCAN === 'true',
} as const
