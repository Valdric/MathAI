import { API_URL } from '../config';
import { useAuthStore } from '../store/authStore';
import { apiRequest, extractApiError } from './http';

export interface IChatSessionApi {
  id: string;
  title: string;
  subject: string | null;
  grade: string | null;
  created_at: string;
  updated_at: string;
}

export interface IMessageApi {
  id: number;
  sender: string;
  text: string;
  timestamp: string;
}

export type SearchMethod = 'hybrid' | 'vector' | 'bm25';

export interface IAskQuestionPayload {
  question: string;
  grade: string | null;
  subject: string | null;
  attachment?: string | null;
  use_rag?: boolean;
  search_method?: SearchMethod;
  use_reranking?: boolean;
}

export interface IAskQuestionResponse {
  answer: string;
  user_message_id: number;
  ai_message_id: number;
}

export interface IAgentChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface IAgentChatPayload {
  message: string;
  history: IAgentChatMessage[];
  chat_id?: string;
}

export interface IAgentChatResponse {
  reply: string;
}

export interface IUpdateChatPayload {
  title?: string;
  grade?: string | null;
  subject?: string | null;
}

const getToken = (): string | null => useAuthStore.getState().token;

export const getChatsApi = (): Promise<IChatSessionApi[]> => {
  return apiRequest<IChatSessionApi[]>('/api/chats/', {
    token: getToken(),
    fallbackError: 'Gagal memuat daftar obrolan',
  });
};

export const getMessagesApi = (chatId: string): Promise<IMessageApi[]> => {
  return apiRequest<IMessageApi[]>(`/api/chats/${chatId}/messages`, {
    token: getToken(),
    fallbackError: 'Gagal memuat riwayat pesan',
  });
};

export const createChatApi = (
  title = 'Obrolan Baru',
  grade: string | null = null,
  subject: string | null = null
): Promise<IChatSessionApi> => {
  return apiRequest<IChatSessionApi>('/api/chats/', {
    method: 'POST',
    token: getToken(),
    body: JSON.stringify({ title, grade, subject }),
    fallbackError: 'Gagal membuat obrolan baru',
  });
};

export const updateChatApi = (
  chatId: string,
  payload: IUpdateChatPayload
): Promise<{ message: string }> => {
  return apiRequest<{ message: string }>(`/api/chats/${chatId}`, {
    method: 'PUT',
    token: getToken(),
    body: JSON.stringify(payload),
    fallbackError: 'Gagal memperbarui obrolan',
  });
};

export const deleteChatApi = (chatId: string): Promise<{ message: string }> => {
  return apiRequest<{ message: string }>(`/api/chats/${chatId}`, {
    method: 'DELETE',
    token: getToken(),
    fallbackError: 'Gagal menghapus obrolan',
  });
};

export const deleteAllChatsApi = (): Promise<{ message: string }> => {
  return apiRequest<{ message: string }>('/api/chats/', {
    method: 'DELETE',
    token: getToken(),
    fallbackError: 'Gagal menghapus semua riwayat obrolan',
  });
};

export const askQuestionApi = (
  chatId: string,
  payload: IAskQuestionPayload
): Promise<IAskQuestionResponse> => {
  return apiRequest<IAskQuestionResponse>(`/api/chats/${chatId}/ask`, {
    method: 'POST',
    token: getToken(),
    body: JSON.stringify(payload),
    fallbackError: 'Gagal mengirim pertanyaan',
  });
};

export const askAgentApi = (
  payload: IAgentChatPayload
): Promise<IAgentChatResponse> => {
  return apiRequest<IAgentChatResponse>('/chat', {
    method: 'POST',
    token: getToken(),
    body: JSON.stringify(payload),
    fallbackError: 'Gagal menghubungi agent MathAI',
  });
};

export const askQuestionStreamApi = async (
  chatId: string,
  payload: IAskQuestionPayload,
  onChunk: (chunk: string) => void
): Promise<string> => {
  const token = getToken();
  const response = await fetch(`${API_URL}/api/chats/${chatId}/ask/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errData: unknown = await response.json().catch(() => null);
    if (response.status === 401 && useAuthStore.getState().isAuthenticated) {
      useAuthStore.getState().logout();
    }
    throw new Error(extractApiError(errData, `Gagal mengirim pertanyaan (HTTP ${response.status})`));
  }

  if (!response.body) {
    const text = await response.text();
    if (text) onChunk(text);
    return text;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let fullReply = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const piece = decoder.decode(value, { stream: true });
    if (piece) {
      fullReply += piece;
      onChunk(piece);
    }
  }

  const tail = decoder.decode();
  if (tail) {
    fullReply += tail;
    onChunk(tail);
  }

  return fullReply;
};
