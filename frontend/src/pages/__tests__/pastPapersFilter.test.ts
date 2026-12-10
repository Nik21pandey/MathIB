import { describe, it, expect } from 'vitest';
import { filterOfficialPapersWithCategory } from '../PastPapers';

const SAMPLE = [
  {
    id: 1,
    title: '0580/42 Paper 4 · Oct/Nov 2025',
    curriculum: 'Cambridge IGCSE Mathematics (0580)',
    subject: 'Mathematics',
    category: 'past-year-papers',
    paperNumber: 'Paper 4',
    year: 2025,
    season: 'Oct/Nov',
    zone: 'Variant 2',
    type: 'question' as const,
    isFavorite: false,
    pdfUrl: 'https://storage.googleapis.com/mathib-vault-us/papers/0580/2025/0580_42_qp.pdf',
    markschemeUrl: 'https://storage.googleapis.com/mathib-vault-us/markschemes/0580/2025/0580_42_ms.pdf',
  },
  {
    id: 2,
    title: '0606/11 Paper 1 · May/June 2024',
    curriculum: 'Cambridge IGCSE Additional Mathematics (0606)',
    subject: 'Additional Mathematics',
    category: 'past-year-papers',
    paperNumber: 'Paper 1',
    year: 2024,
    season: 'May/June',
    zone: 'Variant 1',
    type: 'question' as const,
    isFavorite: false,
    pdfUrl: 'https://storage.googleapis.com/mathib-vault-us/papers/0606/2024/0606_11_qp.pdf',
  },
  {
    id: 3,
    title: 'AA HL Calculus Integration Worksheet',
    curriculum: 'IBDP Mathematics AA HL',
    subject: 'Mathematics',
    category: 'topical-past-papers',
    paperNumber: 'Topical Pack',
    year: 2025,
    season: 'Topical',
    zone: 'Standard',
    type: 'question' as const,
    isFavorite: false,
    pdfUrl: 'https://storage.googleapis.com/mathib-vault-us/papers/ibdp-aa-hl/2025/calc_qp.pdf',
    markschemeUrl: 'https://storage.googleapis.com/mathib-vault-us/markschemes/ibdp-aa-hl/2025/calc_ms.pdf',
  },
];

describe('filterOfficialPapersWithCategory', () => {
  it('filters topical-past-papers, past-year-papers, and solved-past-papers categories accurately', () => {
    expect(filterOfficialPapersWithCategory(SAMPLE, {}, '', 'topical-past-papers').map((p) => p.id)).toEqual([3]);
    expect(filterOfficialPapersWithCategory(SAMPLE, {}, '', 'past-year-papers').map((p) => p.id)).toEqual([1, 2]);
    expect(filterOfficialPapersWithCategory(SAMPLE, {}, '', 'solved-past-papers').map((p) => p.id)).toEqual([1, 3]);
  });

  it('filters across all curricula, papers, seasons, years, zones, and subjects', () => {
    expect(filterOfficialPapersWithCategory(SAMPLE, { curriculum: 'cambridge-igcse-additional-mathematics-0606' }, '').map((p) => p.id)).toEqual([2]);
    expect(filterOfficialPapersWithCategory(SAMPLE, { curriculum: 'ibdp-mathematics-aa-hl', paper: 'topical-pack', season: 'topical' }, '').map((p) => p.id)).toEqual([3]);
    expect(filterOfficialPapersWithCategory(SAMPLE, { paper: 'paper-1', year: '2024' }, '').map((p) => p.id)).toEqual([2]);
    expect(filterOfficialPapersWithCategory(SAMPLE, { subject: 'additional-mathematics' }, '').map((p) => p.id)).toEqual([2]);
    expect(filterOfficialPapersWithCategory(SAMPLE, { zone: 'variant-2' }, '').map((p) => p.id)).toEqual([1]);
    expect(filterOfficialPapersWithCategory(SAMPLE, {}, 'Integration').map((p) => p.id)).toEqual([3]);
  });
});
