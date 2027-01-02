import { create } from 'zustand';
import type { IChatSession, IMessage } from '../types/chat';
import { useAuthStore } from './authStore';
import {
  askAgentApi,
  askQuestionStreamApi,
  createChatApi,
  deleteAllChatsApi,
  deleteChatApi,
  getChatsApi,
  getMessagesApi,
  updateChatApi,
  type IAgentChatMessage,
  type SearchMethod,
} from '../services/chat.service';

export const resolveSearchMethod = (useBm25: boolean, useVector: boolean): SearchMethod => {
  if (useBm25 && !useVector) return 'bm25';
  if (useVector && !useBm25) return 'vector';
  return 'hybrid';
};

export interface IChatState {
  chats: IChatSession[];
  activeChatId: string | null;
  searchQuery: string;
  isSidebarOpen: boolean;
  isFocusMode: boolean;
  isAgentMode: boolean;
  useRag: boolean;
  useBm25: boolean;
  useVector: boolean;
  useReranking: boolean;
  isSettingsOpen: boolean;
  isProfileOpen: boolean;
  isLoading: boolean;
  userId: string;
  theme: 'light' | 'dark';
  isAppLoading: boolean;

  initUserId: () => void;
  fetchChats: () => Promise<void>;
  fetchMessages: (chatId: string) => Promise<void>;
  createNewChat: () => Promise<void>;
  selectChat: (id: string) => void;
  deleteChat: (id: string) => Promise<void>;
  deleteAllChats: () => Promise<void>;
  setCurriculum: (id: string, grade: string | null, subject: string | null) => Promise<void>;
  sendMessage: (text: string, attachment?: string | null) => Promise<void>;
  setSearchQuery: (query: string) => void;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  toggleFocusMode: () => void;
  toggleAgentMode: () => void;
  setUseRag: (value: boolean) => void;
  setSearchMethod: (method: SearchMethod) => void;
  setUseReranking: (value: boolean) => void;
  toggleSettings: () => void;
  toggleProfile: () => void;
  clearAllData: () => void;
  toggleTheme: () => void;
  setTheme: (theme: 'light' | 'dark') => void;
  setAppLoading: (loading: boolean) => void;
}

export const useChatStore = create<IChatState>()((set, get) => ({
  chats: [],
  activeChatId: null,
  searchQuery: '',
  isSidebarOpen: typeof window !== 'undefined' ? window.innerWidth >= 1024 : true,
  isFocusMode: false,
  isAgentMode: false,
  useRag: true,
  useBm25: true,
  useVector: true,
  useReranking: true,
  isSettingsOpen: false,
  isProfileOpen: false,
  isLoading: false,
  userId: '',
  theme: 'light',
  isAppLoading: true,

  initUserId: () => {
    const manualTheme = localStorage.getItem('theme') as 'light' | 'dark' | null;
    const currentTheme = manualTheme || get().theme || 'light';
    get().setTheme(currentTheme);

    let storedId = localStorage.getItem('mathaiUserId');
    if (!storedId) {
      storedId =
        'user-' +
        Math.random().toString(36).substring(2, 15) +
        Math.random().toString(36).substring(2, 15);
      localStorage.setItem('mathaiUserId', storedId);
    }
    set({ userId: storedId });

    // Coba load chats jika sudah login
    if (useAuthStore.getState().isAuthenticated) {
      get()
        .fetchChats()
        .finally(() => {
          set({ isAppLoading: false });
        });
    } else {
      setTimeout(() => {
        set({ isAppLoading: false });
      }, 600);
    }
  },

  fetchChats: async () => {
    try {
      const data = await getChatsApi();

      const formattedChats: IChatSession[] = data.map((c) => ({
        id: c.id,
        title: c.title,
        grade: c.grade,
        subject: c.subject,
        createdAt: c.created_at,
        messages: [], // Akan di-load nanti saat dipilih
      }));

      set({ chats: formattedChats });

      // Jika ada chat tapi tidak ada yang aktif, aktifkan yang pertama dan muat pesannya
      const currentActiveId = get().activeChatId;
      if (
        formattedChats.length > 0 &&
        (!currentActiveId || !formattedChats.find((c) => c.id === currentActiveId))
      ) {
        get().selectChat(formattedChats[0].id);
      }
    } catch (err) {
      console.error(err);
    }
  },

  fetchMessages: async (chatId: string) => {
    try {
      set({ isLoading: true });
      const data = await getMessagesApi(chatId);

      const messages: IMessage[] = data.map((m) => ({
        id: m.id.toString(),
        sender: m.sender === 'user' ? 'user' : 'bot',
        text: m.text,
        timestamp: m.timestamp,
      }));

      set((state) => ({
        chats: state.chats.map((c) => (c.id === chatId ? { ...c, messages } : c)),
        isLoading: false,
      }));
    } catch (err) {
      console.error(err);
      set({ isLoading: false });
    }
  },

  createNewChat: async () => {
    try {
      const c = await createChatApi('Obrolan Baru');

      const newChat: IChatSession = {
        id: c.id,
        title: c.title,
        grade: c.grade,
        subject: c.subject,
        createdAt: c.created_at,
        messages: [],
      };

      const isCompactViewport = typeof window !== 'undefined' && window.innerWidth < 1024;
      set((state) => ({
        chats: [newChat, ...state.chats],
        activeChatId: newChat.id,
        isSidebarOpen: isCompactViewport ? false : state.isSidebarOpen,
      }));
    } catch (err) {
      console.error(err);
    }
  },

  selectChat: (id: string) => {
    const isCompactViewport = typeof window !== 'undefined' && window.innerWidth < 1024;
    set((state) => ({
      activeChatId: id,
      isSidebarOpen: isCompactViewport ? false : state.isSidebarOpen,
    }));
    get().fetchMessages(id);
  },

  deleteChat: async (id: string) => {
    try {
      await deleteChatApi(id);

      set((state) => {
        const updatedChats = state.chats.filter((chat) => chat.id !== id);
        let nextActiveId = state.activeChatId;
        if (state.activeChatId === id) {
          nextActiveId = updatedChats.length > 0 ? updatedChats[0].id : null;
        }
        return {
          chats: updatedChats,
          activeChatId: nextActiveId,
        };
      });

      const nextActiveId = get().activeChatId;
      if (nextActiveId) {
        get().fetchMessages(nextActiveId);
      }
    } catch (err) {
      console.error(err);
    }
  },

  deleteAllChats: async () => {
    await deleteAllChatsApi();
    get().clearAllData();
  },

  setCurriculum: async (id: string, grade: string | null, subject: string | null) => {
    const chat = get().chats.find((c) => c.id === id);
    if (!chat) return;

    const title =
      chat.title === 'Obrolan Baru' && subject && grade
        ? `${subject} - ${grade}`
        : chat.title;

    // Optimistic update
    set((state) => ({
      chats: state.chats.map((c) => (c.id === id ? { ...c, grade, subject, title } : c)),
    }));

    try {
      await updateChatApi(id, { title, grade, subject });
    } catch (err) {
      console.error(err);
    }
  },

  sendMessage: async (text: string, attachment?: string | null) => {
    const { activeChatId, chats, isLoading } = get();
    if (!activeChatId || isLoading) return;

    const activeChat = chats.find((c) => c.id === activeChatId);
    if (!activeChat) return;

    // Optimistic user message (sertakan format [attachment: ...] jika terdapat lampiran dokumen)
    const optimisticText = attachment ? `[attachment: ${attachment}]\n${text}` : text;
    const userMsg: IMessage = {
      id: 'temp-' + Date.now(),
      sender: 'user',
      text: optimisticText,
      timestamp: new Date().toISOString(),
    };

    set((state) => ({
      isLoading: true,
      chats: state.chats.map((c) => {
        if (c.id === activeChatId) {
          let updatedTitle = c.title;
          if (c.title === 'Obrolan Baru' && (!c.subject || !c.grade)) {
            updatedTitle = text.length > 20 ? text.substring(0, 20) + '...' : text;
          }
          return {
            ...c,
            title: updatedTitle,
            messages: [...c.messages, userMsg],
          };
        }
        return c;
      }),
    }));

    // Update title in backend if we changed it
    const updatedChat = get().chats.find((c) => c.id === activeChatId);
    if (updatedChat && updatedChat.title !== activeChat.title) {
      updateChatApi(activeChatId, { title: updatedChat.title }).catch(console.error);
    }

    const streamBotId = 'stream-' + Date.now();
    let hasReceivedChunk = false;

    try {
      if (get().isAgentMode) {
        // Kirim history dari state aktif & chat_id agar backend menyimpan pasangan pesan ke SQLite
        const history: IAgentChatMessage[] = activeChat.messages
          .filter((m) => !m.id.startsWith('msg-error-') && m.text.trim())
          .map((m) => ({
            role: m.sender === 'user' ? 'user' : 'assistant',
            content: m.text,
          }));
        const res = await askAgentApi({ message: text, history, chat_id: activeChatId });
        const botMsg: IMessage = {
          id: 'agent-' + Date.now(),
          sender: 'bot',
          text: res.reply,
          timestamp: new Date().toISOString(),
        };
        set((state) => ({
          isLoading: false,
          chats: state.chats.map((c) =>
            c.id === activeChatId ? { ...c, messages: [...c.messages, botMsg] } : c
          ),
        }));
        return;
      }

      await askQuestionStreamApi(
        activeChatId,
        {
          question: text,
          grade: activeChat.grade,
          subject: activeChat.subject,
          attachment: attachment || null,
          use_rag: get().useRag,
          search_method: resolveSearchMethod(get().useBm25, get().useVector),
          use_reranking: get().useReranking,
        },
        (chunk) => {
          hasReceivedChunk = true;
          set((state) => ({
            chats: state.chats.map((c) => {
              if (c.id !== activeChatId) return c;
              const existingIdx = c.messages.findIndex((m) => m.id === streamBotId);
              if (existingIdx === -1) {
                const botMsg: IMessage = {
                  id: streamBotId,
                  sender: 'bot',
                  text: chunk,
                  timestamp: new Date().toISOString(),
                };
                return { ...c, messages: [...c.messages, botMsg] };
              }
              const updated = [...c.messages];
              updated[existingIdx] = {
                ...updated[existingIdx],
                text: updated[existingIdx].text + chunk,
              };
              return { ...c, messages: updated };
            }),
          }));
        }
      );

      // Sinkronkan ID pesan persisten sebelum isLoading=false agar tidak race dengan pengiriman pesan berikutnya
      const persisted = await getMessagesApi(activeChatId).catch(() => null);
      if (persisted && persisted.length > 0) {
        const synced: IMessage[] = persisted.map((m) => ({
          id: m.id.toString(),
          sender: m.sender === 'user' ? 'user' : 'bot',
          text: m.text,
          timestamp: m.timestamp,
        }));
        set((state) => ({
          isLoading: false,
          chats: state.chats.map((c) => {
            if (c.id !== activeChatId) return c;
            // Pertahankan bubble fallback error sementara di UI bila balasan error memang tidak disimpan ke DB
            if (synced.length < c.messages.length) return c;
            return { ...c, messages: synced };
          }),
        }));
      } else {
        set({ isLoading: false });
      }
    } catch (error: unknown) {
      console.error('Error sending message:', error);
      let displayErrorText =
        'Maaf, terjadi kesalahan saat menghubungi server. Pastikan server backend Anda berjalan.';
      if (error instanceof Error && error.message && !error.message.includes('Failed to fetch')) {
        displayErrorText = error.message;
      }
      const errorMsg: IMessage = {
        id: 'msg-error-' + Date.now(),
        sender: 'bot',
        text: displayErrorText,
        timestamp: new Date().toISOString(),
      };
      set((state) => ({
        isLoading: false,
        chats: state.chats.map((c) => {
          if (c.id !== activeChatId) return c;
          const baseMsgs = hasReceivedChunk ? c.messages : c.messages.filter((m) => m.id !== streamBotId);
          return { ...c, messages: [...baseMsgs, errorMsg] };
        }),
      }));
    }
  },

  setSearchQuery: (query: string) => {
    set({ searchQuery: query });
  },

  toggleSidebar: () => set((state) => ({ isSidebarOpen: !state.isSidebarOpen })),
  setSidebarOpen: (open: boolean) => set({ isSidebarOpen: open }),
  toggleAgentMode: () => set((state) => ({ isAgentMode: !state.isAgentMode })),
  setUseRag: (value) => set({ useRag: value }),
  setSearchMethod: (method) =>
    set({
      useBm25: method !== 'vector',
      useVector: method !== 'bm25',
    }),
  setUseReranking: (value) => set({ useReranking: value }),
  toggleFocusMode: () => {
    set((state) => {
      const nextMode = !state.isFocusMode;
      try {
        if (nextMode) {
          if (!document.fullscreenElement) {
            document.documentElement.requestFullscreen().catch(() => {});
          }
        } else {
          if (document.fullscreenElement) {
            document.exitFullscreen().catch(() => {});
          }
        }
      } catch {
        // Abaikan jika browser tidak mengizinkan fullscreen
      }
      return { isFocusMode: nextMode };
    });
  },
  toggleSettings: () => set((state) => ({ isSettingsOpen: !state.isSettingsOpen })),
  toggleProfile: () => set((state) => ({ isProfileOpen: !state.isProfileOpen })),

  clearAllData: () => {
    set({
      chats: [],
      activeChatId: null,
      isSettingsOpen: false,
      isProfileOpen: false,
      isSidebarOpen: false,
      isFocusMode: false,
    });
  },

  setTheme: (theme: 'light' | 'dark') => {
    const root = window.document.documentElement;
    if (theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
    localStorage.setItem('theme', theme);
    set({ theme });
  },

  toggleTheme: () => {
    const currentTheme = get().theme;
    const nextTheme = currentTheme === 'light' ? 'dark' : 'light';
    get().setTheme(nextTheme);
  },

  setAppLoading: (loading: boolean) => {
    set({ isAppLoading: loading });
  },
}));
