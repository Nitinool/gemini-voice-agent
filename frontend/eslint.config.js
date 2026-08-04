import js from '@eslint/js';
import globals from 'globals';
import tseslint from 'typescript-eslint';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';

export default tseslint.config(
  { ignores: ['dist', 'node_modules'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // react-hooks v7 的新规则过于激进：mount 读 localStorage / 信号到达触发 fetch
      // 这类正常模式都会被标 error。关掉它，保留 rules-of-hooks / exhaustive-deps。
      'react-hooks/set-state-in-effect': 'off',
      // refs 规则（v7 新增）对定时器状态机等有意模式也报错，降为 warn
      'react-hooks/refs': 'warn',
      // immutability 规则误报 window.location.href 赋值（正常导航）等，关掉
      'react-hooks/immutability': 'off',
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }],
    },
  },
);
