"""
Management command: seed_official_papers
Loads official examination papers (with authentic Google Cloud Storage URLs)
into the database from official_papers.json using bulk operations so Render
startup seeding completes in ~1 second without triggering GCS network probes.
"""

import hashlib
import json
from pathlib import Path
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from apps.papers.models import Category, Paper
from apps.filters.models import FilterType, FilterOption

DEFAULT_FILE = Path(__file__).resolve().parent.parent.parent / 'seed' / 'official_papers.json'
GCS_PREFIX = 'storage.googleapis.com/mathib-vault-us/'

CATEGORY_META = {
    'past-year-papers': {
        'name': 'Past Year Papers',
        'description': 'Official Past Year Examination Papers and Mark Schemes',
        'display_order': 1,
        'is_main': True,
    },
    'topical-past-papers': {
        'name': 'Topical Past Papers',
        'description': 'Topical Practice Booklets, Revision Worksheets and Mark Schemes',
        'display_order': 2,
        'is_main': True,
    },
}

FILTER_TYPE_META = {
    'curriculum': ('Curriculum', 1),
    'paper': ('Paper', 2),
    'subject': ('Subject', 3),
    'year': ('Year', 4),
    'season': ('Season', 5),
    'zone': ('Zone', 6),
}


def _strip_gcs_prefix(url: str) -> str:
    if not url:
        return ''
    if GCS_PREFIX in url:
        return url.split(GCS_PREFIX, 1)[-1]
    return url


def _deterministic_filter_code(opt_name_str: str) -> str:
    raw_code = slugify(opt_name_str).upper().replace('-', '_')
    if not raw_code:
        raw_code = f"OPT_{hashlib.md5(opt_name_str.encode('utf-8')).hexdigest()[:8].upper()}"
    if len(raw_code) > 50:
        return f"{raw_code[:43]}_{hashlib.md5(opt_name_str.encode('utf-8')).hexdigest()[:6].upper()}"
    return raw_code


class Command(BaseCommand):
    help = 'Seeds official past examination and topical papers from official_papers.json'

    def add_arguments(self, parser):
        parser.add_argument('--file', default=str(DEFAULT_FILE), help='Path to official_papers.json')

    @transaction.atomic
    def handle(self, *args, **options):
        path = Path(options['file'])
        if not path.exists():
            self.stdout.write(self.style.WARNING(f"{path} not found. Skipping official papers seeding."))
            return

        papers_data = json.loads(path.read_text(encoding='utf-8'))
        self.stdout.write(f"Seeding {len(papers_data)} official papers from {path.name}...")

        # 1. Cache Categories
        category_cache = {c.slug: c for c in Category.objects.all()}
        category_by_name = {c.name.lower(): c for c in category_cache.values()}

        def get_category(cat_slug: str) -> Category:
            slug = (cat_slug or 'past-year-papers').strip() or 'past-year-papers'
            if slug in category_cache:
                return category_cache[slug]
            meta = CATEGORY_META.get(slug, {
                'name': slug.replace('-', ' ').title()[:100],
                'description': 'Official Mathematics Papers & Mark Schemes',
                'display_order': 10,
                'is_main': True,
            })
            existing = category_by_name.get(meta['name'].lower())
            if existing:
                category_cache[slug] = existing
                return existing
            cat = Category.objects.create(
                slug=slug,
                name=meta['name'],
                description=meta['description'],
                display_order=meta['display_order'],
                is_main=meta['is_main'],
                is_free=True,
                is_active=True,
            )
            category_cache[slug] = cat
            category_by_name[cat.name.lower()] = cat
            return cat

        # 2. Cache FilterTypes & FilterOptions
        ftype_cache = {ft.slug: ft for ft in FilterType.objects.all()}
        ftype_by_name = {ft.name.lower(): ft for ft in ftype_cache.values()}

        def get_filter_type(type_slug: str) -> FilterType:
            if type_slug in ftype_cache:
                return ftype_cache[type_slug]
            type_name, order = FILTER_TYPE_META.get(type_slug, (type_slug.title(), 10))
            existing = ftype_by_name.get(type_name.lower())
            if existing:
                ftype_cache[type_slug] = existing
                return existing
            ft = FilterType.objects.create(
                slug=type_slug,
                name=type_name,
                display_order=order,
                is_active=True,
                show_in_frontend=True,
            )
            ftype_cache[type_slug] = ft
            ftype_by_name[ft.name.lower()] = ft
            return ft

        for fslug in FILTER_TYPE_META:
            get_filter_type(fslug)

        opt_by_name = {}
        opt_by_code = {}
        for opt in FilterOption.objects.select_related('filter_type').all():
            opt_by_name[(opt.filter_type_id, opt.name.lower())] = opt
            if opt.code:
                opt_by_code[(opt.filter_type_id, opt.code.upper())] = opt

        def get_or_create_filter_option(type_slug: str, opt_val) -> FilterOption | None:
            if opt_val is None or str(opt_val).strip() == '':
                return None
            ftype = get_filter_type(type_slug)
            opt_name_str = str(opt_val).strip()[:200]
            opt = opt_by_name.get((ftype.id, opt_name_str.lower()))
            if opt:
                return opt
            opt_code = _deterministic_filter_code(opt_name_str)
            opt = opt_by_code.get((ftype.id, opt_code))
            if opt:
                opt_by_name[(ftype.id, opt_name_str.lower())] = opt
                return opt
            opt_slug = slugify(opt_name_str)[:220] or f"opt-{opt_code.lower()}"
            opt = FilterOption.objects.create(
                filter_type=ftype,
                name=opt_name_str,
                code=opt_code,
                slug=opt_slug,
            )
            opt_by_name[(ftype.id, opt_name_str.lower())] = opt
            opt_by_code[(ftype.id, opt_code)] = opt
            return opt

        # 3. Preload existing papers to detect inserts vs lightweight updates
        existing_papers = {}
        for paper in Paper.objects.prefetch_related('filters').all():
            existing_papers[paper.title] = paper

        to_create = []
        to_update = []
        desired_filters_by_title = {}

        for p in papers_data:
            title = str(p.get('title') or '').strip()[:255]
            if not title:
                continue

            pdf_name = _strip_gcs_prefix(p.get('pdfUrl') or '')
            ms_name = _strip_gcs_prefix(p.get('markschemeUrl') or '')
            thumb_name = _strip_gcs_prefix(p.get('thumbnailUrl') or '')
            cat_obj = get_category(p.get('category') or 'past-year-papers')
            page_count = int(p.get('totalPages') or 16)

            filter_objs = [
                get_or_create_filter_option('curriculum', p.get('curriculum')),
                get_or_create_filter_option('paper', p.get('paperNumber')),
                get_or_create_filter_option('subject', p.get('subject')),
                get_or_create_filter_option('year', p.get('year')),
                get_or_create_filter_option('season', p.get('season')),
                get_or_create_filter_option('zone', p.get('zone')),
            ]
            desired_filters_by_title[title] = [f for f in filter_objs if f is not None]

            existing = existing_papers.get(title)
            if existing is None:
                paper_obj = Paper(
                    title=title,
                    category=cat_obj,
                    page_count=page_count,
                    is_active=True,
                    is_free=True,
                )
                if pdf_name:
                    paper_obj.pdf_file.name = pdf_name
                if ms_name:
                    paper_obj.markscheme_file.name = ms_name
                if thumb_name:
                    paper_obj.thumbnail.name = thumb_name
                to_create.append(paper_obj)
            else:
                changed = False
                if existing.category_id != cat_obj.id:
                    existing.category = cat_obj
                    changed = True
                if existing.page_count != page_count:
                    existing.page_count = page_count
                    changed = True
                if not existing.is_active:
                    existing.is_active = True
                    changed = True
                if not existing.is_free:
                    existing.is_free = True
                    changed = True
                if pdf_name and existing.pdf_file.name != pdf_name:
                    existing.pdf_file.name = pdf_name
                    changed = True
                if ms_name and existing.markscheme_file.name != ms_name:
                    existing.markscheme_file.name = ms_name
                    changed = True
                if thumb_name and existing.thumbnail.name != thumb_name:
                    existing.thumbnail.name = thumb_name
                    changed = True
                if changed:
                    to_update.append(existing)

        if to_create:
            Paper.objects.bulk_create(to_create, batch_size=500)
        if to_update:
            Paper.objects.bulk_update(
                to_update,
                ['category', 'page_count', 'is_active', 'is_free', 'pdf_file', 'markscheme_file', 'thumbnail'],
                batch_size=500,
            )

        # 4. Sync M2M filters cleanly in bulk
        refreshed_papers = {
            p.title: p for p in Paper.objects.filter(title__in=list(desired_filters_by_title.keys())).prefetch_related('filters')
        }
        through_model = Paper.filters.through
        m2m_to_insert = []
        m2m_updated_papers = 0

        for title, desired_opts in desired_filters_by_title.items():
            paper_obj = refreshed_papers.get(title)
            if not paper_obj:
                continue
            desired_ids = {f.id for f in desired_opts}
            current_ids = {f.id for f in paper_obj.filters.all()}
            if desired_ids == current_ids:
                continue
            if current_ids:
                # Paper exists with outdated filter links: update its M2M set directly
                paper_obj.filters.set(desired_opts)
            else:
                for opt_id in desired_ids:
                    m2m_to_insert.append(through_model(paper_id=paper_obj.id, filteroption_id=opt_id))
            m2m_updated_papers += 1

        if m2m_to_insert:
            through_model.objects.bulk_create(m2m_to_insert, ignore_conflicts=True, batch_size=2000)

        self.stdout.write(
            self.style.SUCCESS(
                f"Successfully seeded {len(desired_filters_by_title)} official papers "
                f"(created={len(to_create)}, updated={len(to_update)}, filter_syncs={m2m_updated_papers})."
            )
        )
