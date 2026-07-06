"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ChatMessage, User } from "./types";
import { getCurrentUserId } from "./api";

// ----------------------------------------------------------------------
// Chat store — message history for the current session.
// Not persisted across reloads on purpose: each browser tab/session
// starts fresh, matching the "New chat" behaviour in chat/page.tsx.
// ----------------------------------------------------------------------
interface ChatStoreState {
  messages: ChatMessage[];
  isStreaming: boolean;
  addMessage: (message: ChatMessage) => void;
  setIsStreaming: (value: boolean) => void;
  clearMessages: () => void;
}

export const useChatStore = create<ChatStoreState>((set) => ({
  messages: [],
  isStreaming: false,
  addMessage: (message) =>
    set((state) => ({ messages: [...state.messages, message] })),
  setIsStreaming: (value) => set({ isStreaming: value }),
  clearMessages: () => set({ messages: [] }),
}));

// ----------------------------------------------------------------------
// UI store — sidebar / layout state, persisted so it survives reloads.
// ----------------------------------------------------------------------
interface UIStoreState {
  sidebarOpen: boolean;
  toggleSidebar: () => void;
  setSidebarOpen: (value: boolean) => void;
}

export const useUIStore = create<UIStoreState>()(
  persist(
    (set) => ({
      sidebarOpen: true,
      toggleSidebar: () =>
        set((state) => ({ sidebarOpen: !state.sidebarOpen })),
      setSidebarOpen: (value) => set({ sidebarOpen: value }),
    }),
    { name: "afb_ui_store" }
  )
);

// ----------------------------------------------------------------------
// User store — lightweight profile info. The actual identity used for
// data isolation is the persisted id from getCurrentUserId() in api.ts;
// this store just holds display info (name/email) shown in the sidebar
// and settings page.
// ----------------------------------------------------------------------
interface UserStoreState {
  user: User;
  setUser: (user: Partial<User>) => void;
  logout: () => void;
}

const defaultUser = (): User => ({
  id: typeof window !== "undefined" ? getCurrentUserId() : "demo_user",
  name: "Demo User",
  email: "demo@aifinancialbrain.app",
});

export const useUserStore = create<UserStoreState>()(
  persist(
    (set) => ({
      user: defaultUser(),
      setUser: (partial) =>
        set((state) => ({ user: { ...state.user, ...partial } })),
      logout: () => {
        if (typeof window !== "undefined") {
          window.localStorage.removeItem("afb_user_id");
        }
        set({ user: defaultUser() });
      },
    }),
    { name: "afb_user_store" }
  )
);
