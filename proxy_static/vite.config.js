import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig({
  base: '',
  plugins: [vue()],
  build: {
    rollupOptions: {
      input: {
        'classic-features': resolve(__dirname, 'src/classic-features.js')
      },
      output: {
        entryFileNames: 'static/assets/[name].js',
        assetFileNames: 'static/assets/[name][extname]'
      }
    }
  }
})
