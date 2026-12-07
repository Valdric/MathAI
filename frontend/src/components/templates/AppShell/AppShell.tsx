import React, { useEffect } from 'react';
import { useChatStore } from '../../../store/chatStore';

export interface IAppShellProps {
  sidebar: React.ReactNode;
  content: React.ReactNode;
}

export const AppShell: React.FC<IAppShellProps> = ({ sidebar, content }) => {
  const { isSidebarOpen, isFocusMode, setSidebarOpen } = useChatStore();

  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1024px)');
    if (!mq.matches) {
      setSidebarOpen(false);
    }
    const handleViewportChange = (e: MediaQueryListEvent) => {
      if (!e.matches) {
        setSidebarOpen(false);
      }
    };
    mq.addEventListener('change', handleViewportChange);
    return () => mq.removeEventListener('change', handleViewportChange);
  }, [setSidebarOpen]);

  return (
    <div className="flex w-full h-dvh overflow-hidden bg-slate-50 dark:bg-slate-950 text-slate-800 dark:text-slate-100 transition-colors duration-300">
      {/* Sidebar Section */}
      {sidebar}

      {/* Backdrop overlay on mobile & tablet (< lg) when sidebar is open */}
      {isSidebarOpen && !isFocusMode && (
        <div
          className="fixed inset-0 z-40 bg-slate-950/40 dark:bg-slate-950/65 backdrop-blur-xs lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Main Content Section */}
      <main className="flex-1 flex flex-col h-full min-w-0 overflow-hidden relative">
        {content}
      </main>
    </div>
  );
};
