import { create } from 'zustand';

/** App-wide UI state. P02+ grows this (theme, panels, timeline zoom…). */
interface UiState {
  showDetails: boolean;
  toggleDetails: () => void;
}

export const useUiStore = create<UiState>((set) => ({
  showDetails: false,
  toggleDetails: () => set((s) => ({ showDetails: !s.showDetails })),
}));
