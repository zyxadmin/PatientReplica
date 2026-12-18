import js from '@eslint/js'
import { defineConfig, globalIgnores } from 'eslint/config'
import vue from 'eslint-plugin-vue'
import ts from 'typescript-eslint'

export default defineConfig(
  globalIgnores([
    '.cache/**',
    '.pnpm-store/**',
    'dist/**',
    'test-results/**',
    'playwright-report/**',
    'src/types/generated/**',
  ]),
  js.configs.recommended,
  ts.configs.recommended,
  vue.configs['flat/essential'],
  {
    files: ['**/*.vue'],
    languageOptions: {
      globals: { AbortController: 'readonly', performance: 'readonly' },
      parserOptions: { parser: ts.parser },
    },
  },
  { files: ['src/views/**/index.vue'], rules: { 'vue/multi-word-component-names': 'off' } },
)
