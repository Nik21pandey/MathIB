import React, { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Filter,
  ArrowRight,
  Eye,
  X,
  CornerDownLeft,
  Command,
  Sparkles,
} from 'lucide-react';
import officialPapersData from '../data/official_papers.json';

interface TerminalAction {
  id: string;
  category: 'filter' | 'viewer' | 'navigation' | 'ai';
  title: string;
  description: string;
  badge?: string;
  keywords: string[];
  run: () => void;
}

export interface MathIBCommandPaletteProps {
  isOpen: boolean;
  onOpen?: () => void;
  onClose: () => void;
  onApplyFilter?: (key: string, value: string) => void;
  onClearFilters?: () => void;
  onSelectPaperByQuery?: (query: string) => void;
  onToggleMarkScheme?: (active: boolean) => void;
  onPageChange?: (delta: number) => void;
  onDownloadCurrent?: (type: 'qp' | 'ms') => void;
  activeFiltersCount?: number;
  totalPapersCount?: number;
}

export const MathIBCommandPalette: React.FC<MathIBCommandPaletteProps> = ({
  isOpen,
  onOpen,
  onClose,
  onApplyFilter,
  onClearFilters,
  onToggleMarkScheme,
  onDownloadCurrent,
  activeFiltersCount = 0,
  totalPapersCount = (officialPapersData as unknown[]).length,
}) => {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const navigateAndClose = (path: string) => {
    navigate(path);
    onClose();
  };

  const triggerFilter = (key: string, value: string) => {
    if (onApplyFilter) {
      onApplyFilter(key, value);
    } else {
      navigate(`/papers?${key}=${encodeURIComponent(value)}`);
    }
    onClose();
  };

  // Auto-focus input when opened
  useEffect(() => {
    if (isOpen) {
      setTimeout(() => inputRef.current?.focus(), 50);
      setQuery('');
      setSelectedIndex(0);
    }
  }, [isOpen]);

  // Global key listener for Ctrl+K / Cmd+K, custom open event, and Esc
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (isOpen) {
          onClose();
        } else if (onOpen) {
          onOpen();
        }
      } else if (e.key === 'Escape' && isOpen) {
        e.preventDefault();
        onClose();
      }
    };
    const handleCustomOpen = () => {
      if (!isOpen && onOpen) onOpen();
    };
    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('mathib:open-palette', handleCustomOpen);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('mathib:open-palette', handleCustomOpen);
    };
  }, [isOpen, onOpen, onClose]);

  // Predefined command actions
  const allActions: TerminalAction[] = [
    // AI Tools & Navigation
    {
      id: 'nav-topical',
      category: 'navigation',
      title: 'Open Topical Past Papers Bank',
      description: 'Filter 109 curated IB, IGCSE, MYP & A-Level exam questions by topic & difficulty',
      badge: 'Topical',
      keywords: ['topical', 'questions', 'bank', 'practice', 'topic'],
      run: () => navigateAndClose('/topical'),
    },
    {
      id: 'nav-daily5',
      category: 'navigation',
      title: 'Start Daily 5 Adaptive Drill',
      description: 'Daily mixed 5-question exam warm-up with spaced-repetition practice',
      badge: 'Daily 5',
      keywords: ['daily', 'daily 5', 'drill', 'warmup', 'adaptive'],
      run: () => navigateAndClose('/daily-5'),
    },
    {
      id: 'ai-bifurcator',
      category: 'ai',
      title: 'AI PDF Bifurcator & Difficulty Extractor',
      description: 'Upload any exam PDF to bifurcate into Topic, Subtopic & Difficulty',
      badge: 'AI Engine',
      keywords: ['bifurcate', 'extract', 'ai', 'difficulty', 'analyze', 'upload pdf'],
      run: () => navigateAndClose('/bifurcator'),
    },
    {
      id: 'nav-worksheet',
      category: 'navigation',
      title: 'Tool: Worksheet & Exam Builder',
      description: 'Build custom print-ready problem sheets and tests with paired mark schemes',
      badge: 'Builder',
      keywords: ['worksheet', 'builder', 'exam builder', 'custom test', 'print'],
      run: () => navigateAndClose('/worksheet-builder'),
    },
    {
      id: 'nav-syllabus',
      category: 'navigation',
      title: 'Navigate: Learn by Syllabus',
      description: 'Browse structured formula notes, diagrams & drills across all syllabuses',
      badge: 'Learn',
      keywords: ['syllabus', 'learn', 'curriculum', 'topics', 'notes'],
      run: () => navigateAndClose('/learn'),
    },
    {
      id: 'nav-papers',
      category: 'navigation',
      title: 'Official Past Papers & Mark Schemes',
      description: 'Search and preview official Cambridge, IB, and Edexcel question papers',
      badge: 'Papers',
      keywords: ['papers', 'past papers', 'official', 'markscheme'],
      run: () => navigateAndClose('/papers'),
    },
    {
      id: 'nav-bundles',
      category: 'navigation',
      title: 'Mock & Revision Bundles',
      description: 'Explore complete mock paper packs and revision bundles',
      badge: 'Bundles',
      keywords: ['bundles', 'mock', 'packs', 'store'],
      run: () => navigateAndClose('/bundles'),
    },
    {
      id: 'nav-topical-pdfs',
      category: 'navigation',
      title: 'Browse Official Topical PDF Booklets & Worksheets',
      description: 'View & download clean topical past-paper packs and revision notes with mark schemes',
      badge: 'Topical PDFs',
      keywords: ['topical pdf', 'worksheets', 'revision notes', 'packs', 'savemyexams'],
      run: () => navigateAndClose('/papers?category=topical-past-papers'),
    },
    {
      id: 'filter-p4',
      category: 'filter',
      title: 'Filter: Paper 4 (Extended / Calculator)',
      description: 'Isolate all Cambridge Paper 4 calculator examinations',
      badge: 'Paper 4',
      keywords: ['p4', 'paper 4', 'paper-4', 'calculator'],
      run: () => triggerFilter('paper', 'paper-4'),
    },
    {
      id: 'filter-p2',
      category: 'filter',
      title: 'Filter: Paper 2 (Non-Calculator / Core)',
      description: 'Isolate all Paper 2 examinations',
      badge: 'Paper 2',
      keywords: ['p2', 'paper 2', 'paper-2', 'non-calculator'],
      run: () => triggerFilter('paper', 'paper-2'),
    },
    {
      id: 'filter-p6',
      category: 'filter',
      title: 'Filter: Paper 6 (Investigation & Modelling)',
      description: 'Isolate all 0607 Paper 6 investigation and modelling examinations',
      badge: 'Paper 6',
      keywords: ['p6', 'paper 6', 'paper-6', 'investigation', 'modelling'],
      run: () => triggerFilter('paper', 'paper-6'),
    },
    {
      id: 'filter-0580',
      category: 'filter',
      title: 'Curriculum: Cambridge IGCSE Mathematics (0580)',
      description: 'Filter to Cambridge 0580 Mathematics papers & mark schemes',
      badge: '0580',
      keywords: ['0580', 'igcse 0580', 'core', 'extended', 'cambridge math'],
      run: () => triggerFilter('curriculum', 'cambridge-igcse-mathematics-0580'),
    },
    {
      id: 'filter-0607',
      category: 'filter',
      title: 'Curriculum: Cambridge IGCSE International Mathematics (0607)',
      description: 'Filter to Cambridge 0607 International Mathematics papers',
      badge: '0607',
      keywords: ['0607', 'international math', 'igcse 0607'],
      run: () => triggerFilter('curriculum', 'cambridge-igcse-international-mathematics-0607'),
    },
    {
      id: 'filter-0606',
      category: 'filter',
      title: 'Curriculum: Cambridge IGCSE Additional Mathematics (0606)',
      description: 'Filter to Cambridge 0606 Additional Mathematics papers',
      badge: '0606',
      keywords: ['0606', 'add math', 'additional mathematics'],
      run: () => triggerFilter('curriculum', 'cambridge-igcse-additional-mathematics-0606'),
    },
    {
      id: 'filter-aa-hl',
      category: 'filter',
      title: 'Curriculum: IBDP Mathematics AA HL',
      description: 'Filter to IB Diploma Analysis & Approaches Higher Level papers',
      badge: 'AA HL',
      keywords: ['ibdp', 'aa hl', 'analysis', 'approaches', 'higher level'],
      run: () => triggerFilter('curriculum', 'ibdp-mathematics-aa-hl'),
    },
    {
      id: 'filter-ai-hl',
      category: 'filter',
      title: 'Curriculum: IBDP Mathematics AI HL',
      description: 'Filter to IB Diploma Applications & Interpretation Higher Level papers',
      badge: 'AI HL',
      keywords: ['ibdp', 'ai hl', 'applications', 'interpretation'],
      run: () => triggerFilter('curriculum', 'ibdp-mathematics-ai-hl'),
    },
    {
      id: 'filter-9709',
      category: 'filter',
      title: 'Curriculum: Cambridge AS & A-Level Mathematics (9709)',
      description: 'Filter to Cambridge 9709 Pure, Mechanics & Statistics papers',
      badge: '9709',
      keywords: ['9709', 'a level', 'as level', 'pure math', 'statistics', 'mechanics'],
      run: () => triggerFilter('curriculum', 'cambridge-as-a-level-mathematics-9709'),
    },
    {
      id: 'filter-4ma1',
      category: 'filter',
      title: 'Curriculum: Pearson Edexcel IGCSE Mathematics A (4MA1)',
      description: 'Filter to Edexcel 4MA1 Higher & Foundation papers',
      badge: '4MA1',
      keywords: ['4ma1', 'edexcel', 'pearson', '1h', '2h'],
      run: () => triggerFilter('curriculum', 'pearson-edexcel-igcse-mathematics-a-4ma1'),
    },
    {
      id: 'filter-2026',
      category: 'filter',
      title: 'Year: 2026 Examination Series',
      description: 'View the latest 2026 official question papers and mark schemes',
      badge: 'Latest',
      keywords: ['2026', 'latest', 'newest'],
      run: () => triggerFilter('year', '2026'),
    },
    {
      id: 'filter-2025',
      category: 'filter',
      title: 'Year: 2025 Examination Series',
      description: 'Filter papers from the 2025 examination year',
      badge: '2025',
      keywords: ['2025'],
      run: () => triggerFilter('year', '2025'),
    },
    {
      id: 'filter-2024',
      category: 'filter',
      title: 'Year: 2024 Examination Series',
      description: 'Filter papers from the 2024 examination year',
      badge: '2024',
      keywords: ['2024'],
      run: () => triggerFilter('year', '2024'),
    },
    // Filters - Seasons
    {
      id: 'filter-febmarch',
      category: 'filter',
      title: 'Season: February / March (India / Series 2)',
      description: 'Filter papers from the Feb/March exam series',
      badge: 'Feb/March',
      keywords: ['feb', 'march', 'february', 'm26', 'm25'],
      run: () => triggerFilter('season', 'febmarch'),
    },
    {
      id: 'filter-mayjune',
      category: 'filter',
      title: 'Season: May / June (Summer Series)',
      description: 'Filter papers from the May/June examination series',
      badge: 'May/June',
      keywords: ['may', 'june', 'summer', 's25', 's24'],
      run: () => triggerFilter('season', 'mayjune'),
    },
    {
      id: 'filter-octnov',
      category: 'filter',
      title: 'Season: October / November (Winter Series)',
      description: 'Filter papers from the Oct/Nov examination series',
      badge: 'Oct/Nov',
      keywords: ['oct', 'nov', 'winter', 'w25', 'w24'],
      run: () => triggerFilter('season', 'octnov'),
    },
    ...(onClearFilters
      ? [
          {
            id: 'clear-filters',
            category: 'filter' as const,
            title: 'Reset & Clear All Active Filters',
            description: 'Reset all dropdowns and display the full official paper catalog',
            badge: 'Reset',
            keywords: ['clear', 'reset', 'all', 'restore'],
            run: () => {
              onClearFilters();
              onClose();
            },
          },
        ]
      : []),
    ...(onToggleMarkScheme
      ? [
          {
            id: 'view-ms',
            category: 'viewer' as const,
            title: 'Viewer: Switch to Mark Scheme (MS)',
            description: 'Toggle right-hand vector canvas to the official Cambridge Mark Scheme',
            badge: 'Mark Scheme',
            keywords: ['ms', 'markscheme', 'mark scheme', 'answers', 'solution', 'criteria'],
            run: () => {
              onToggleMarkScheme(true);
              onClose();
            },
          },
          {
            id: 'view-qp',
            category: 'viewer' as const,
            title: 'Viewer: Switch to Question Paper (QP)',
            description: 'Toggle right-hand vector canvas to the official Question Paper booklet',
            badge: 'Question Paper',
            keywords: ['qp', 'question paper', 'booklet', 'questions'],
            run: () => {
              onToggleMarkScheme(false);
              onClose();
            },
          },
        ]
      : []),
    ...(onDownloadCurrent
      ? [
          {
            id: 'download-qp',
            category: 'viewer' as const,
            title: 'Download: Question Paper PDF',
            description: 'Instantly download the active official Question Paper PDF',
            badge: 'PDF',
            keywords: ['download qp', 'get qp', 'save qp'],
            run: () => {
              onDownloadCurrent('qp');
              onClose();
            },
          },
          {
            id: 'download-ms',
            category: 'viewer' as const,
            title: 'Download: Mark Scheme PDF',
            description: 'Instantly download the active official Mark Scheme PDF',
            badge: 'PDF',
            keywords: ['download ms', 'get ms', 'save ms'],
            run: () => {
              onDownloadCurrent('ms');
              onClose();
            },
          },
        ]
      : []),
  ];

  // Filter actions based on user query
  const filteredActions = allActions.filter((action) => {
    if (!query.trim()) return true;
    const q = query.toLowerCase().trim();
    if (action.title.toLowerCase().includes(q)) return true;
    if (action.description.toLowerCase().includes(q)) return true;
    return action.keywords.some((k) => k.toLowerCase().includes(q));
  });

  // Handle arrow navigation and Enter
  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev < filteredActions.length - 1 ? prev + 1 : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev > 0 ? prev - 1 : filteredActions.length - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (filteredActions[selectedIndex]) {
        filteredActions[selectedIndex].run();
      }
    }
  };

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center pt-16 sm:pt-24 px-4 bg-slate-950/70 backdrop-blur-sm animate-fade-in">
      <div className="fixed inset-0" onClick={onClose} />

      <div
        className="w-full max-w-2xl bg-slate-900 border border-slate-700/80 rounded-2xl shadow-2xl overflow-hidden flex flex-col text-slate-100 relative z-10"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-2.5 bg-slate-950 border-b border-slate-800 text-xs text-slate-400">
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-rose-500/80"></span>
            <span className="w-2.5 h-2.5 rounded-full bg-amber-500/80"></span>
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-500/80"></span>
            <span className="ml-2 font-mono font-bold text-slate-300 flex items-center gap-1.5">
              <Command className="w-3.5 h-3.5 text-blue-400" />
              MathIB Command Palette
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span className="font-mono text-[11px] text-slate-500">
              {totalPapersCount} papers loaded · {activeFiltersCount} filters active
            </span>
            <button onClick={onClose} className="p-1 rounded text-slate-400 hover:text-white hover:bg-slate-800">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Command Search Input Bar */}
        <div className="relative flex items-center px-4 py-3.5 border-b border-slate-800 bg-slate-900/90">
          <span className="text-blue-400 font-mono font-bold mr-2 text-sm select-none">&gt;</span>
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
            onKeyDown={handleKeyDown}
            placeholder="Type a paper (p4, 0580), year (2026), command (ms, qp, clear), or search keyword..."
            className="w-full bg-transparent text-sm text-white placeholder-slate-500 focus:outline-none font-mono"
          />
          {query && (
            <button onClick={() => setQuery('')} className="p-1 text-slate-500 hover:text-slate-300">
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {/* Action Suggestions List */}
        <div ref={listRef} className="max-h-80 overflow-y-auto divide-y divide-slate-800/60 p-1.5">
          {filteredActions.length === 0 ? (
            <div className="py-8 px-4 text-center text-xs text-slate-400">
              No commands match &quot;{query}&quot;. Try typing <code className="text-blue-400">p4</code>, <code className="text-blue-400">0580</code>, <code className="text-blue-400">2026</code>, or <code className="text-blue-400">ms</code>.
            </div>
          ) : (
            filteredActions.map((action, idx) => {
              const isSelected = idx === selectedIndex;
              return (
                <div
                  key={action.id}
                  onClick={() => action.run()}
                  onMouseEnter={() => setSelectedIndex(idx)}
                  className={`flex items-center justify-between px-3.5 py-2.5 rounded-xl cursor-pointer transition ${
                    isSelected ? 'bg-blue-600/90 text-white' : 'text-slate-300 hover:bg-slate-800/60'
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={`p-1.5 rounded-lg ${
                        isSelected
                          ? 'bg-blue-700 text-white'
                          : 'bg-slate-800 text-slate-400'
                      }`}
                    >
                      {action.category === 'filter' && <Filter className="w-4 h-4" />}
                      {action.category === 'viewer' && <Eye className="w-4 h-4" />}
                      {action.category === 'navigation' && <ArrowRight className="w-4 h-4" />}
                      {action.category === 'ai' && <Sparkles className="w-4 h-4 text-amber-400" />}
                    </div>

                    <div className="min-w-0">
                      <div className="text-xs font-semibold leading-tight truncate flex items-center gap-2">
                        <span>{action.title}</span>
                        {action.badge && (
                          <span
                            className={`text-[10px] font-mono px-1.5 py-0.5 rounded ${
                              isSelected
                                ? 'bg-blue-800/80 text-blue-100'
                                : 'bg-slate-800 text-slate-400 border border-slate-700'
                            }`}
                          >
                            {action.badge}
                          </span>
                        )}
                      </div>
                      <div
                        className={`text-[11px] truncate mt-0.5 ${
                          isSelected ? 'text-blue-100' : 'text-slate-500'
                        }`}
                      >
                        {action.description}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 text-xs flex-shrink-0 ml-3">
                    {isSelected && (
                      <span className="flex items-center gap-1 text-[11px] font-mono bg-blue-700/80 px-2 py-0.5 rounded text-blue-100">
                        Press Enter <CornerDownLeft className="w-3 h-3" />
                      </span>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Footer with Shortcut Hints */}
        <div className="flex items-center justify-between px-4 py-2 bg-slate-950 border-t border-slate-800 text-[11px] text-slate-400 font-mono">
          <div className="flex items-center gap-3">
            <span>
              <kbd className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] text-slate-300">↑</kbd>{' '}
              <kbd className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] text-slate-300">↓</kbd> Navigate
            </span>
            <span>
              <kbd className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] text-slate-300">↵</kbd> Select
            </span>
            <span>
              <kbd className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] text-slate-300">ESC</kbd> Close
            </span>
          </div>
          <div className="text-slate-500">
            Powered by MathIB Engine
          </div>
        </div>
      </div>
    </div>
  );
};

export default MathIBCommandPalette;
