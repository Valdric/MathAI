import React, { useState, useRef, useEffect } from 'react';
import {
  Menu,
  Send,
  MessageSquare,
  Maximize2,
  Minimize2,
  Calculator as CalcIcon,
  Sigma,
  Sun,
  Moon,
  BookOpen,
  Database,
  RotateCcw,
  ChevronUp,
  Check,
} from 'lucide-react';
import { resolveSearchMethod, useChatStore } from '../../../store/chatStore';
import type { SearchMethod } from '../../../services/chat.service';
import { useAuthStore } from '../../../store/authStore';
import { API_URL } from '../../../config';
import { ChatBubble } from '../../molecules/ChatBubble';
import { ProfileMenu } from '../../molecules/ProfileMenu';
import { WelcomeForm } from '../WelcomeForm';
import { VerifiedMaterialCard } from '../VerifiedMaterialCard';
import { CalculatorModal } from '../CalculatorModal';
import { getTopicCurriculum } from '../../../data/curriculumData';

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
    isAgentMode,
    toggleAgentMode,
    useRag,
    setUseRag,
    useBm25,
    useVector,
    useReranking,
    setSearchMethod,
    setUseReranking,
    theme,
    setTheme,
  } = useChatStore();
  const user = useAuthStore((state) => state.user);
  const isAdmin = user?.role?.toLowerCase() === 'admin';
  const [inputText, setInputText] = useState('');
  const [isCalcOpen, setIsCalcOpen] = useState(false);
  const [isModeMenuOpen, setIsModeMenuOpen] = useState(false);

  useEffect(() => {
    if (!isAdmin && isAgentMode) {
      toggleAgentMode();
    }
  }, [isAdmin, isAgentMode, toggleAgentMode]);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const modeMenuRef = useRef<HTMLDivElement | null>(null);

  const activeSearchMethod = resolveSearchMethod(useBm25, useVector);
  const roleKey = (user?.role || 'user').toLowerCase();
  const roleLabel = roleKey.charAt(0).toUpperCase() + roleKey.slice(1);
  const roleBadgeClass =
    roleKey === 'admin'
      ? 'bg-purple-100 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border-purple-300 dark:border-purple-700'
      : 'bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border-emerald-300 dark:border-emerald-700';

  const activeChat = chats.find((c) => c.id === activeChatId);
  const hasCurriculum = Boolean(activeChat?.grade && activeChat?.subject);
  const topicData = activeChat?.subject
    ? getTopicCurriculum(activeChat.subject, activeChat.grade || undefined)
    : null;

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

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [activeChat?.messages, isLoading]);

  useEffect(() => {
    if (!isModeMenuOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (modeMenuRef.current && !modeMenuRef.current.contains(event.target as Node)) {
        setIsModeMenuOpen(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsModeMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [isModeMenuOpen]);

  const handleSelectRagMode = (mode: SearchMethod | 'off') => {
    if (mode === 'off') {
      setUseRag(false);
    } else {
      setUseRag(true);
      setSearchMethod(mode);
    }
    setIsModeMenuOpen(false);
  };

  const activeModeLabel = !useRag
    ? 'Tanpa RAG'
    : activeSearchMethod === 'hybrid'
      ? 'Hybrid RRF'
      : activeSearchMethod === 'bm25'
        ? 'BM25'
        : 'Vector';

  const handleSend = () => {
    const text = inputText.trim();
    if (!text || isLoading) return;
    sendMessage(text);
    setInputText('');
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
          {isAdmin && (
            <>
              <a
                href={`${API_URL}/upload`}
                className="inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium transition-all"
                title="Buka halaman Knowledge Base"
                aria-label="Knowledge Base"
              >
                <BookOpen size={14} className="text-emerald-600 dark:text-emerald-400" />
                <span className="hidden lg:inline">Knowledge Base</span>
              </a>

              <a
                href={`${API_URL}/data-operasional`}
                className="inline-flex items-center gap-1.5 p-2 lg:px-2.5 lg:py-1.5 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium transition-all"
                title="Buka halaman Data Operasional"
                aria-label="Data Operasional"
              >
                <Database size={14} className="text-emerald-600 dark:text-emerald-400" />
                <span className="hidden lg:inline">Data Operasional</span>
              </a>
            </>
          )}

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

          <span
            className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border shrink-0 ${roleBadgeClass}`}
            title={`Role aktif: ${roleLabel}`}
          >
            [{roleLabel}]
          </span>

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

            {/* Toolbar Meta: Indikator Metode Aktif & Toggle Mode Agent (kiri) + Badge Pesan & Reset (kanan) */}
            <div className={`w-full ${isFocusMode ? 'max-w-5xl' : 'max-w-3xl'} flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-slate-500 dark:text-slate-400 select-none transition-all duration-300`}>
              <div className="flex flex-wrap items-center gap-2">
                <span
                  data-testid="active-search-indicator"
                  className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border font-medium ${
                    isAgentMode || useRag
                      ? 'bg-emerald-50/90 dark:bg-emerald-950/40 border-emerald-200/80 dark:border-emerald-800/70 text-emerald-700 dark:text-emerald-300'
                      : 'bg-slate-100 dark:bg-slate-800/90 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                  }`}
                >
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      isAgentMode || useRag ? 'bg-emerald-500 animate-pulse' : 'bg-slate-400 dark:bg-slate-500'
                    }`}
                  />
                  <span>
                    {isAgentMode
                      ? 'Sedang digunakan: Mode Agent (SQL + RAG)'
                      : useRag
                        ? `Sedang digunakan: ${activeModeLabel}${useReranking ? ' · Rerank' : ''}`
                        : 'Sedang digunakan: Tanpa RAG'}
                  </span>
                </span>

                {isAdmin && (
                  <label
                    htmlFor="agentModeToggle"
                    className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border font-medium cursor-pointer transition-colors ${
                      isAgentMode
                        ? 'bg-emerald-600 border-emerald-600 text-white'
                        : 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                    }`}
                    title="Aktifkan LangGraph Agent agar sistem otomatis memilih SQL Tool atau RAG"
                  >
                    <input
                      id="agentModeToggle"
                      type="checkbox"
                      checked={isAgentMode}
                      onChange={() => {
                        if (!isAgentMode) setIsModeMenuOpen(false);
                        toggleAgentMode();
                      }}
                      className="size-3 rounded accent-emerald-600 cursor-pointer"
                    />
                    <span>Mode Agent</span>
                  </label>
                )}
              </div>

              <div className="flex items-center gap-2">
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

              {/* Dropdown Mode RAG & Rerank (gaya drop-up ala Gemini) */}
              <div ref={modeMenuRef} className="relative shrink-0">
                <button
                  type="button"
                  data-testid="rag-mode-trigger"
                  disabled={isAgentMode}
                  onClick={() => setIsModeMenuOpen((prev) => !prev)}
                  aria-haspopup="menu"
                  aria-expanded={!isAgentMode && isModeMenuOpen}
                  title={
                    isAgentMode
                      ? 'Dinonaktifkan saat Mode Agent aktif (Agent memilih RAG/SQL otomatis)'
                      : 'Pilih mode pencarian RAG dan Cross-Encoder Rerank'
                  }
                  className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 sm:py-2 rounded-full bg-slate-100 dark:bg-slate-800/90 hover:bg-slate-200/80 dark:hover:bg-slate-700/80 text-slate-700 dark:text-slate-200 text-xs font-medium transition-colors cursor-pointer select-none disabled:opacity-45 disabled:cursor-not-allowed"
                >
                  <span data-testid="search-method-badge" className="truncate max-w-28 sm:max-w-none">
                    {isAgentMode ? 'Agent' : activeModeLabel}
                  </span>
                  {!isAgentMode && useRag && useReranking && (
                    <span
                      className="hidden md:inline-block w-1.5 h-1.5 rounded-full bg-emerald-500"
                      title="Rerank Cross-Encoder aktif"
                    />
                  )}
                  <ChevronUp
                    size={14}
                    className={`text-slate-500 dark:text-slate-400 transition-transform duration-200 ${
                      !isAgentMode && isModeMenuOpen ? 'rotate-180' : ''
                    }`}
                  />
                </button>

                {!isAgentMode && isModeMenuOpen && (
                  <div
                    role="menu"
                    aria-label="Pengaturan Mode Pencarian RAG"
                    className="absolute bottom-full right-0 mb-2.5 w-[min(18rem,calc(100vw-2rem))] sm:w-80 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200/90 dark:border-slate-700/80 shadow-xl p-1.5 z-50 text-left select-none"
                  >
                    {(
                      [
                        {
                          id: 'hybrid',
                          title: 'Hybrid RRF',
                          desc: 'Gabungan kata kunci & makna (paling akurat)',
                        },
                        {
                          id: 'bm25',
                          title: 'BM25',
                          desc: 'Pencarian kata kunci & istilah rumus eksak',
                        },
                        {
                          id: 'vector',
                          title: 'Vector',
                          desc: 'Pencarian semantik berdasarkan makna kalimat',
                        },
                        {
                          id: 'off',
                          title: 'Tanpa RAG',
                          desc: 'Jawab langsung tanpa pencarian Knowledge Base',
                        },
                      ] as const
                    ).map((opt) => {
                      const isSelected =
                        opt.id === 'off' ? !useRag : useRag && activeSearchMethod === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          role="menuitemradio"
                          aria-checked={isSelected}
                          onClick={() => handleSelectRagMode(opt.id)}
                          className={`w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-left transition-colors cursor-pointer ${
                            isSelected
                              ? 'bg-emerald-50/90 dark:bg-emerald-950/40'
                              : 'hover:bg-slate-100 dark:hover:bg-slate-800/80'
                          }`}
                        >
                          <span className="w-4 flex items-center justify-center shrink-0">
                            {isSelected && (
                              <Check size={15} className="text-emerald-600 dark:text-emerald-400" />
                            )}
                          </span>
                          <span className="flex-1 min-w-0">
                            <span className="block text-xs font-semibold text-slate-800 dark:text-slate-100">
                              {opt.title}
                            </span>
                            <span className="block text-[11px] text-slate-500 dark:text-slate-400 truncate">
                              {opt.desc}
                            </span>
                          </span>
                          {isSelected && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-100 dark:bg-emerald-900/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-700/70 shrink-0">
                              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                              <span>Aktif</span>
                            </span>
                          )}
                        </button>
                      );
                    })}

                    <div className="my-1.5 border-t border-slate-200/80 dark:border-slate-800" />

                    <button
                      type="button"
                      id="useRerankingToggle"
                      role="menuitemcheckbox"
                      aria-checked={useReranking}
                      disabled={!useRag || isAgentMode}
                      onClick={() => setUseReranking(!useReranking)}
                      className="w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-xl text-left hover:bg-slate-100 dark:hover:bg-slate-800/80 transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                    >
                      <span className="min-w-0 pl-6">
                        <span className="block text-xs font-semibold text-slate-800 dark:text-slate-100">
                          Rerank (Cross-Encoder)
                        </span>
                        <span className="block text-[11px] text-slate-500 dark:text-slate-400 truncate">
                          {!useRag
                            ? 'Aktifkan mode RAG untuk memakai Rerank'
                            : useReranking
                              ? 'Sortir ulang top-20 kandidat aktif'
                              : 'Nonaktif (respon lebih cepat)'}
                        </span>
                      </span>
                      <span
                        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors ${
                          useRag && useReranking
                            ? 'bg-emerald-600'
                            : 'bg-slate-300 dark:bg-slate-700'
                        }`}
                      >
                        <span
                          className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform ${
                            useRag && useReranking ? 'translate-x-4.5' : 'translate-x-1'
                          }`}
                        />
                      </span>
                    </button>
                  </div>
                )}
              </div>

              <button
                onClick={handleSend}
                disabled={!inputText.trim() || isLoading}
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
