import { create } from 'zustand'
import {
  addThread, appendMockExchange, initialStudio, selectThread, setMediaEnabled, setMode,
  type RunMode, type StudioState,
} from './threadModel.ts'

type StudioActions = {
  newSession: () => void
  selectSession: (id: string) => void
  setSessionMode: (id: string, mode: RunMode) => void
  toggleMedia: (id: string, enabled: boolean) => void
  submitPreview: (id: string, input: string) => void
}

export const useStudio = create<StudioState & StudioActions>()((set) => ({
  ...initialStudio(crypto.randomUUID()),
  newSession: () => set((state) => addThread(state, crypto.randomUUID())),
  selectSession: (id) => set((state) => selectThread(state, id)),
  setSessionMode: (id, mode) => set((state) => setMode(state, id, mode)),
  toggleMedia: (id, enabled) => set((state) => setMediaEnabled(state, id, enabled)),
  submitPreview: (id, input) => set((state) =>
    appendMockExchange(state, id, input, crypto.randomUUID(), crypto.randomUUID())),
}))
