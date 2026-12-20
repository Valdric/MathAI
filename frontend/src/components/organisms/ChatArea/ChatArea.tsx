import React, { useState, useRef, useEffect, useCallback } from 'react';
import {
  Menu,
  Send,
  MessageSquare,
  FileText,
  X,
  Loader2,
  Maximize2,
  Minimize2,
  Calculator as CalcIcon,
  Camera,
  Sigma,
  Sun,
  Moon,
  BookOpen,
  RotateCcw,
} from 'lucide-react';
import { resolveSearchMethod, useChatStore } from '../../../store/chatStore';
import { useAuthStore } from '../../../store/authStore';
import { API_URL } from '../../../config';
import { ChatBubble } from '../../molecules/ChatBubble';
import { ProfileMenu } from '../../molecules/ProfileMenu';
import { WelcomeForm } from '../WelcomeForm';
import { VerifiedMaterialCard } from '../VerifiedMaterialCard';
import { CalculatorModal } from '../CalculatorModal';
import { getTopicCurriculum } from '../../../data/curriculumData';

interface IUploadedDoc {
  filename: string;
  chunks: number;
  kelas?: string | null;
  bab?: string | null;
}

export const ChatArea: React.FC = () => {
  const {
    chats,
    activeChatId,
    isLoading,
    sendMessage,
    createNewChat,
    setCurriculum,
    isSidebarOpen,
    toggleSidebar,
    isFocusMode,
    toggleFocusMode,
    useRag,
    toggleUseRag,
    useBm25,
    useVector,
    useReranking,
    toggleUseBm25,
    toggleUseVector,
    toggleUseReranking,
    theme,
    setTheme,
  } = useChatStore();
  const user = useAuthStore((state) => state.user);
  const token = useAuthStore((state) => state.token);
  const [inputText, setInputText] = useState('');
  const [uploadedDocs, setUploadedDocs] = useState<IUploadedDoc[]>([]);
  const [activeAttachment, setActiveAttachment] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadNotice, setUploadNotice] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);
  const [isCalcOpen, setIsCalcOpen] = useState(false);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const activeChat = chats.find((c) => c.id === activeChatId);
  const hasCurriculum = Boolean(activeChat?.grade && activeChat?.subject);
  const topicData = activeChat?.subject
    ? getTopicCurriculum(activeChat.subject, activeChat.grade || undefined)
    : null;

  const fetchUploadedDocs = useCallback(async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/documents`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setUploadedDocs(data.documents || []);
      }
    } catch {
      // Abaikan jika gagal memuat dokumen awal
    }
  }, [token]);

  useEffect(() => {
    fetchUploadedDocs();
  }, [fetchUploadedDocs]);

  useEffect(() => {
    const handleFullscreenChange = () => {
      // Jika user menekan ESC dan keluar dari mode fullscreen browser, sinkronkan state fokus
      if (!document.fullscreenElement && isFocusMode) {
        toggleFocusMode();
      }
    };
    document.addEventListener('fullscreenchange', handleFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', handleFullscreenChange);
  }, [isFocusMode, toggleFocusMode]);

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || !token) return;

    setIsUploading(true);
    setUploadNotice(null);
    const formData = new FormData();
    formData.append('file', file);
    if (activeChat?.grade) formData.append('kelas', activeChat.grade);
    if (activeChat?.subject) formData.append('bab', activeChat.subject);

    try {
      const res = await fetch(`${API_URL}/upload`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 401) {
          useAuthStore.getState().logout();
        }
        throw new Error(data.detail || `Gagal mengunggah file (${res.status})`);
      }
      const attachedName = data.filename || file.name;
      setActiveAttachment(attachedName);
      setUploadNotice({
        type: 'ok',
        text: data.message || `File ${attachedName} siap dikirim bersama pertanyaan Anda.`,
      });
      await fetchUploadedDocs();
    } catch (err: any) {
      setUploadNotice({
        type: 'err',
        text: err.message || 'Gagal mengunggah dokumen.',
      });
    } finally {
      setIsUploading(false);
    }
  };

  const handleDeleteDoc = async (filename: string) => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/documents/${encodeURIComponent(filename)}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        setUploadedDocs((prev) => prev.filter((d) => d.filename !== filename));
        setUploadNotice({ type: 'ok', text: `Dokumen ${filename} dihapus dari RAG.` });
      }
    } catch {
      setUploadNotice({ type: 'err', text: `Gagal menghapus dokumen ${filename}.` });
    }
  };

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [activeChat?.messages, isLoading]);

  const handleSend = () => {
    const text = inputText.trim();
    if ((!text && !activeAttachment) || isLoading || isUploading) return;
    const finalText = text || `Tolong baca, analisis, dan selesaikan soal pada lampiran ${activeAttachment} langkah demi langkah.`;
    sendMessage(finalText, activeAttachment);
    setInputText('');
    setActiveAttachment(null);
    setUploadNotice(null);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleQuickChipClick = (chipText: string) => {
    const cleanPrompt = chipText.replace(/^#\s*[A-Z]+:\s*/, '');
    setInputText((prev) => (prev ? `${prev} ${cleanPrompt}` : cleanPrompt));
    textareaRef.current?.focus();
  };

  const handleInsertFormulaSymbol = () => {
    setInputText((prev) => `${prev} $f(x) = $ `);
    textareaRef.current?.focus();
  };

  const handleResetConversation = async () => {
    if (isLoading || !activeChat) return;
    if (!window.confirm('Mulai percakapan baru? Riwayat di sesi aktif ini akan direset.')) {
      return;
    }
    const prevGrade = activeChat.grade;
    const prevSubject = activeChat.subject;
    await createNewChat();
    const newId = useChatStore.getState().activeChatId;
    if (newId && (prevGrade || prevSubject)) {
      await setCurriculum(newId, prevGrade, prevSubject);
    }
  };

  const HISTORY_WINDOW = 6;
  const messageCount = activeChat?.messages.length ?? 0;
  const isWindowingActive = messageCount > HISTORY_WINDOW;
  const isStreamingReply = Boolean(
    activeChat?.messages.some((m) => m.id.startsWith('stream-'))
  );

  return (
    <div className="flex-1 flex flex-col h-full bg-slate-50/60 dark:bg-slate-950/20 overflow-hidden relative transition-all w-full">
      {/* Header Bar */}
      <header className="relative z-30 flex items-center justify-between px-2.5 sm:px-4 md:px-6 py-2.5 sm:py-3 border-b border-slate-200/60 dark:border-slate-800/60 bg-white/80 dark:bg-slate-950/80 backdrop-blur-xl shrink-0 select-none shadow-2xs">
        <div className="flex items-center gap-1.5 sm:gap-3 min-w-0">
          <button
            type="button"
            onClick={toggleSidebar}
            className="p-1.5 sm:p-2 rounded-lg text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-900 hover:text-slate-800 dark:hover:text-slate-100 transition-colors shrink-0"
            title={isSidebarOpen ? 'Tutup sidebar' : 'Buka sidebar'}
            aria-label={isSidebarOpen ? 'Tutup sidebar' : 'Buka sidebar'}
          >
            <Menu size={20} />
          </button>

          {/* Logo */}
          <div className="flex items-center shrink-0">
            <span className="font-extrabold text-sm sm:text-base md:text-lg tracking-tight text-slate-900 dark:text-white">
              Math<span className="text-emerald-600">AI</span>
            </span>
          </div>

          <div className="h-4 w-px bg-slate-200 dark:bg-slate-800 mx-0.5 sm:mx-1 hidden sm:block shrink-0" />

          {/* Breadcrumb Navigasi */}
          {activeChat && hasCurriculum ? (
            <div className="hidden sm:flex items-center gap-1.5 text-xs md:text-sm text-slate-500 dark:text-slate-400 min-w-0">
              <span className="hidden xl:inline shrink-0">Matematika Wajib / Bab 1</span>
              <span className="hidden xl:inline text-slate-300 dark:text-slate-700 shrink-0">|</span>
              <span className="font-bold text-slate-800 dark:text-slate-100 truncate">
                {activeChat.subject}
              </span>
              <span className="px-2 py-0.5 rounded-full text-[10px] md:text-[11px] font-semibold bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-700 shrink-0">
                {activeChat.grade}
              </span>
            </div>
          ) : (
            <span className="hidden sm:inline text-xs md:text-sm font-semibold text-slate-600 dark:text-slate-400 truncate">
              {activeChat ? activeChat.title : 'Obrolan Baru'}
            </span>
          )}
        </div>

        {/* Right Action Tools */}
        <div className="flex items-center gap-1 sm:gap-1.5 md:gap-2 pl-1.5 sm:pl-2 shrink-0">
          <a
            href={`${API_URL}/upload`}
            className="inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium transition-all"
            title="Buka halaman Knowledge Base"
            aria-label="Knowledge Base"
          >
            <BookOpen size={14} className="text-emerald-600 dark:text-emerald-400" />
            <span className="hidden lg:inline">Knowledge Base</span>
          </a>

          <button
            type="button"
            onClick={toggleFocusMode}
            className={`inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border text-xs font-medium transition-all ${
              isFocusMode
                ? 'bg-emerald-600 text-white border-emerald-600 shadow-sm ring-2 ring-emerald-500/30 font-semibold'
                : 'border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300'
            }`}
            title={
              isFocusMode
                ? 'Keluar dari Mode Fokus (Esc)'
                : 'Mode Fokus Penuh (Sembunyikan sidebar & maksimalkan layar)'
            }
            aria-label={isFocusMode ? 'Keluar dari Mode Fokus' : 'Mode Fokus'}
          >
            {isFocusMode ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
            <span className="hidden lg:inline">{isFocusMode ? 'Keluar Fokus' : 'Mode Fokus'}</span>
          </button>

          <button
            type="button"
            onClick={() => setIsCalcOpen(true)}
            className="inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium transition-all"
            title="Buka kalkulator matematika"
            aria-label="Buka kalkulator matematika"
          >
            <CalcIcon size={14} className="text-slate-500" />
            <span className="hidden lg:inline">Kalkulator</span>
          </button>

          <button
            type="button"
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            className="inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium transition-all"
            title={theme === 'dark' ? 'Beralih ke Mode Terang' : 'Beralih ke Mode Gelap'}
            aria-label={theme === 'dark' ? 'Beralih ke Mode Terang' : 'Beralih ke Mode Gelap'}
          >
            {theme === 'dark' ? (
              <>
                <Sun size={14} className="text-amber-500" />
                <span className="hidden lg:inline">Mode Terang</span>
              </>
            ) : (
              <>
                <Moon size={14} className="text-slate-500" />
                <span className="hidden lg:inline">Mode Gelap</span>
              </>
            )}
          </button>

          <ProfileMenu />
        </div>
      </header>

      {/* Main Content Area */}
      {!activeChatId || !activeChat ? (
        <div className="flex-1 flex flex-col items-center justify-center p-8 text-center bg-slate-50 dark:bg-slate-950 text-slate-800 dark:text-slate-200 select-none">
          <MessageSquare size={48} className="text-slate-300 dark:text-slate-700 mb-4 animate-pulse" />
          <h2 className="text-base md:text-xl font-bold mb-2">Mulai Belajar Sekarang</h2>
          <p className="text-sm text-slate-500 max-w-sm leading-relaxed">
            Pilih salah satu riwayat obrolan di sidebar atau buat obrolan baru untuk mulai bertanya pada MathAI.
          </p>
        </div>
      ) : activeChat.grade === null && activeChat.subject === null ? (
        <WelcomeForm />
      ) : (
        <>
          <div className="flex-1 overflow-y-auto w-full px-3 sm:px-4 md:px-8 py-4 sm:py-5">
            <div className={`${isFocusMode ? 'max-w-6xl' : 'max-w-4xl'} w-full mx-auto flex flex-col transition-all duration-300`}>
              {/* TAHAP 3: Kartu Materi & Rumus Terverifikasi Muncul */}
              {topicData && (
                <VerifiedMaterialCard data={topicData} grade={activeChat.grade} />
              )}

              {/* TAHAP 4: Sesi Tanya Jawab (Chat Messages) */}
              {activeChat.messages.length === 0 ? (
                <div className="flex flex-col items-center justify-center p-6 text-center my-4 bg-white/50 dark:bg-slate-900/40 border border-dashed border-slate-200 dark:border-slate-800 rounded-2xl select-none">
                  <div className="w-10 h-10 rounded-xl bg-emerald-100/50 dark:bg-emerald-950/40 flex items-center justify-center text-emerald-600 dark:text-emerald-400 mb-2">
                    <MessageSquare size={18} />
                  </div>
                  <h3 className="text-sm md:text-base font-bold text-slate-800 dark:text-slate-200 mb-1">
                    Materi di atas sudah siap! Sekarang giliranmu bertanya.
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md leading-relaxed">
                    Tanyakan rumus yang belum kamu pahami, minta penjelasan langkah demi langkah, atau ketik soal latihanmu di bawah.
                  </p>
                </div>
              ) : (
                activeChat.messages.map((msg, idx) => (
                  <ChatBubble
                    key={msg.id}
                    message={msg}
                    userName={user?.name || 'Siswa'}
                    onSelectPrompt={handleQuickChipClick}
                    isLastAiMessage={
                      !isLoading &&
                      msg.sender === 'bot' &&
                      idx ===
                        activeChat.messages
                          .map((m) => m.sender)
                          .lastIndexOf('bot')
                    }
                  />
                ))
              )}

              {/* Typing indicator (tampil sebelum token pertama streaming masuk) */}
              {isLoading && !isStreamingReply && <ChatBubble isLoading={true} />}
              <div ref={messagesEndRef} />
            </div>
          </div>

          {/* Input Section & Quick Suggestion Chips */}
          <footer className="px-2.5 sm:px-4 py-2.5 sm:py-3 md:px-8 border-t border-slate-200/60 dark:border-slate-800/60 bg-white/70 dark:bg-slate-950/70 backdrop-blur-xl shrink-0 flex flex-col items-center gap-2 sm:gap-2.5">
            {/* Quick Suggestion Chips (Prompt Pills Sesuai Topik) */}
            {topicData?.quickChips && (
              <div className={`w-full ${isFocusMode ? 'max-w-5xl' : 'max-w-3xl'} flex items-center gap-1.5 overflow-x-auto pb-1 scrollbar-none select-none transition-all duration-300`}>
                {topicData.quickChips.map((chip, cIdx) => (
                  <button
                    key={cIdx}
                    onClick={() => handleQuickChipClick(chip)}
                    className="whitespace-nowrap px-3 py-1 rounded-full text-xs font-semibold bg-slate-100 dark:bg-slate-800/90 hover:bg-emerald-50 dark:hover:bg-emerald-950/40 hover:text-emerald-700 dark:hover:text-emerald-300 border border-slate-200/80 dark:border-slate-700/80 text-slate-700 dark:text-slate-300 transition-all shadow-2xs"
                  >
                    {chip}
                  </button>
                ))}
              </div>
            )}

            {/* Uploaded Documents List */}
            {(uploadedDocs.length > 0 || uploadNotice) && (
              <div className={`w-full ${isFocusMode ? 'max-w-5xl' : 'max-w-3xl'} flex flex-col gap-1.5 transition-all duration-300`}>
                {uploadNotice && (
                  <div
                    className={`flex items-center justify-between text-xs px-3 py-1.5 rounded-lg border ${
                      uploadNotice.type === 'ok'
                        ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-800/50 text-emerald-700 dark:text-emerald-300'
                        : 'bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-800/50 text-red-700 dark:text-red-300'
                    }`}
                  >
                    <span className="truncate">{uploadNotice.text}</span>
                    <button
                      onClick={() => setUploadNotice(null)}
                      className="ml-2 p-0.5 hover:opacity-75 shrink-0"
                    >
                      <X size={14} />
                    </button>
                  </div>
                )}

                {uploadedDocs.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {uploadedDocs.map((doc) => (
                      <div
                        key={doc.filename}
                        className="flex items-center gap-1.5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 text-slate-700 dark:text-slate-300 text-xs px-2.5 py-1 rounded-full shadow-2xs"
                        title={`Terindeks di OpenSearch (${doc.chunks} potongan teks)`}
                      >
                        <FileText size={12} className="text-emerald-600 dark:text-emerald-400 shrink-0" />
                        <span className="truncate max-w-44 font-medium">{doc.filename}</span>
                        <span className="text-[10px] text-slate-400 dark:text-slate-500">
                          ({doc.chunks})
                        </span>
                        <button
                          onClick={() => handleDeleteDoc(doc.filename)}
                          className="text-slate-400 hover:text-red-500 dark:hover:text-red-400 transition-colors ml-0.5"
                          title={`Hapus ${doc.filename}`}
                        >
                          <X size={12} />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Toolbar Meta: Switch Pakai RAG (Mod 14) + Checkbox BM25/Vector -> Hybrid RRF (Mod 18-19) + Badge Pesan (Mod 08) */}
            <div className={`w-full ${isFocusMode ? 'max-w-5xl' : 'max-w-3xl'} flex flex-wrap items-center justify-between gap-2 px-1 transition-all duration-300`}>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <label className="inline-flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={useRag}
                    onChange={toggleUseRag}
                    className="size-3.5 rounded accent-emerald-600 cursor-pointer"
                  />
                  <span className={useRag ? 'font-medium text-emerald-700 dark:text-emerald-400' : ''}>
                    Pakai RAG <span className="hidden sm:inline">(materi kurikulum)</span>
                  </span>
                </label>

                <fieldset
                  disabled={!useRag}
                  className="inline-flex flex-wrap items-center gap-2 text-[11px] text-slate-600 dark:text-slate-400 select-none disabled:opacity-45"
                  aria-label="Metode pencarian (centang keduanya untuk Hybrid RRF)"
                >
                  <label className="inline-flex items-center gap-1 cursor-pointer">
                    <input
                      id="bm25Toggle"
                      type="checkbox"
                      checked={useBm25}
                      onChange={toggleUseBm25}
                      className="size-3 rounded accent-emerald-600 cursor-pointer disabled:cursor-not-allowed"
                    />
                    <span>BM25</span>
                  </label>
                  <label className="inline-flex items-center gap-1 cursor-pointer">
                    <input
                      id="vectorToggle"
                      type="checkbox"
                      checked={useVector}
                      onChange={toggleUseVector}
                      className="size-3 rounded accent-emerald-600 cursor-pointer disabled:cursor-not-allowed"
                    />
                    <span>Vector</span>
                  </label>
                  <span
                    data-testid="search-method-badge"
                    title="Centang BM25 & Vector keduanya (atau kosongkan keduanya) untuk mode Hybrid RRF"
                    className="px-1.5 py-0.5 rounded-full bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 font-semibold uppercase tracking-wide text-[10px]"
                  >
                    {resolveSearchMethod(useBm25, useVector) === 'hybrid'
                      ? 'Hybrid RRF'
                      : resolveSearchMethod(useBm25, useVector).toUpperCase()}
                  </span>
                </fieldset>

                <label
                  className={`inline-flex items-center gap-1 text-[11px] select-none ${
                    useRag
                      ? 'text-slate-600 dark:text-slate-400 cursor-pointer'
                      : 'text-slate-400 dark:text-slate-500 opacity-45 cursor-not-allowed'
                  }`}
                  title="Sortir ulang kandidat top-20 dengan Cross-Encoder (Module 20)"
                >
                  <input
                    id="useRerankingToggle"
                    type="checkbox"
                    checked={useReranking}
                    disabled={!useRag}
                    onChange={toggleUseReranking}
                    className="size-3 rounded accent-emerald-600 cursor-pointer disabled:cursor-not-allowed"
                  />
                  <span>Rerank</span>
                </label>
              </div>

              <div className="flex items-center gap-2 text-[11px] text-slate-500 dark:text-slate-400 select-none">
                <span
                  data-testid="message-count-badge"
                  className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 font-medium text-slate-600 dark:text-slate-300"
                >
                  {messageCount} pesan
                </span>
                {isWindowingActive && (
                  <span
                    data-testid="windowing-note"
                    className="text-amber-600 dark:text-amber-400 font-medium"
                    title="Hanya 6 pesan terakhir yang dikirim ke model AI agar konteks tetap optimal"
                  >
                    — windowing aktif ({HISTORY_WINDOW} pesan terakhir)
                  </span>
                )}
                {messageCount > 0 && (
                  <button
                    type="button"
                    onClick={handleResetConversation}
                    disabled={isLoading}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 transition-colors cursor-pointer disabled:opacity-40"
                    title="Mulai percakapan baru pada materi yang sama"
                  >
                    <RotateCcw size={11} />
                    <span>Reset</span>
                  </button>
                )}
              </div>
            </div>

            {/* Input Bar Form */}
            <div className={`w-full ${isFocusMode ? 'max-w-5xl' : 'max-w-3xl'} flex items-center gap-1 sm:gap-2 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-1.5 sm:p-2 focus-within:border-emerald-500 focus-within:ring-1 focus-within:ring-emerald-500 shadow-xs transition-all duration-300`}>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.docx,.txt,.md,.jpg,.jpeg,.png,.zip,image/*"
                onChange={handleFileChange}
                className="hidden"
              />

              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={isUploading || isLoading}
                title="Unggah file materi/soal (.pdf, .docx, .zip, .md, .txt) atau screenshot/foto soal (.jpg, .png)"
                aria-label="Unggah file atau foto soal"
                className="flex items-center justify-center w-8 h-8 sm:w-9 sm:h-9 rounded-xl text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-emerald-600 dark:hover:text-emerald-400 transition-all shrink-0 disabled:opacity-50"
              >
                {isUploading ? (
                  <Loader2 size={18} className="animate-spin text-emerald-600" />
                ) : (
                  <Camera size={18} />
                )}
              </button>

              <button
                type="button"
                onClick={handleInsertFormulaSymbol}
                title="Sisipkan format rumus matematika LaTeX"
                aria-label="Sisipkan rumus"
                className="flex items-center justify-center w-8 h-8 sm:w-9 sm:h-9 rounded-xl text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-emerald-600 dark:hover:text-emerald-400 transition-all shrink-0"
              >
                <Sigma size={18} />
              </button>

              <textarea
                ref={textareaRef}
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  activeChat?.subject
                    ? `Tanyakan soal tentang ${activeChat.subject}...`
                    : 'Tanya seputar Matematika SMA ke MathAI...'
                }
                rows={1}
                disabled={isLoading}
                className="flex-1 min-w-0 bg-transparent border-none text-slate-800 dark:text-slate-100 placeholder-slate-400 dark:placeholder-slate-500 px-1.5 sm:px-2 py-1.5 outline-none resize-none text-sm md:text-base max-h-32"
              />

              <button
                onClick={handleSend}
                disabled={(!inputText.trim() && !activeAttachment) || isLoading || isUploading}
                className="flex items-center justify-center gap-1.5 px-2.5 sm:px-4 py-2 sm:py-2.5 rounded-xl bg-emerald-700 hover:bg-emerald-800 text-white font-semibold text-xs md:text-sm shadow-sm active:scale-95 transition-all shrink-0 disabled:opacity-40 disabled:cursor-not-allowed disabled:scale-100"
                aria-label="Kirim soal"
              >
                <span className="hidden sm:inline">Kirim Soal</span>
                <Send size={15} />
              </button>
            </div>

            <span className="text-[11px] md:text-xs text-slate-400 dark:text-slate-500 text-center select-none pt-0.5">
              MathAI adalah AI dan dapat membuat kesalahan. Periksa kembali rumus &amp; perhitungan penting.
            </span>
          </footer>
        </>
      )}

      {/* Kalkulator Modal */}
      <CalculatorModal isOpen={isCalcOpen} onClose={() => setIsCalcOpen(false)} />
    </div>
  );
};
