"""Select a page of live comparison groups before hydrating offers and history."""
from datetime import timedelta

from sqlalchemy import text


def live_page(db, *, now, max_age, location, platform, platform_id, store_id, search,
              category, category_rules, title_rules, required, sort, limit, skip, contains_platform):
    filters = [
        "l.data_status='LIVE'", "p.internal_code IN ('dmart','amazon-now','jiomart','bigbasket','blinkit')",
        "l.source_platform=p.internal_code", "l.source_type IN ('LIVE','AUTHORIZED_API')",
        "l.observed_at BETWEEN :cutoff AND :now", "l.imported_at>=l.observed_at",
    ]
    params = dict(now=now, cutoff=now-timedelta(seconds=max_age), required=required, limit=limit, skip=skip)
    if location and location.casefold() != 'all locations':
        filters.append('l.location=:location')
        params['location'] = location.strip()
    if store_id:
        filters.append('l.store_id=:store')
        params['store'] = store_id
    if platform_id is not None:
        filters.append('p.id=:platform_id')
        params['platform_id'] = platform_id
    elif platform and platform.casefold() != 'all':
        filters.append('(p.internal_code=:slug OR lower(p.name)=:platform)')
        params.update(slug=platform.casefold().replace('_','-'), platform=platform.casefold())
    product_join = ''
    filters.append('l.canonical_product_id IS NOT NULL')
    search_column = ''
    search_group = ''
    if search:
        product_join = 'JOIN canonical_products c ON c.id=l.canonical_product_id'
        search_column = ''', (c.name ILIKE :q OR c.brand ILIKE :q OR l.raw_title ILIKE :q
                             OR l.source_brand ILIKE :q) AS search_hit'''
        search_group = 'AND bool_or(search_hit)'
        params['q'] = '%' + search + '%'
    # Preserve duplicate UID/store resolution even for installations without the legacy UID constraint.
    category_filter = ''
    if category and category.casefold() not in {'all', 'all categories'}:
        cases = []
        for index, (column, rules) in enumerate([('c.category', category_rules), ('leader.raw_title', title_rules)]):
            for i, (name, words) in enumerate(rules):
                token = f'cat{index}_{i}'
                params[token] = ['%' + w + '%' for w in words]
                params[token+'_label'] = name
                cases.append(f'WHEN lower({column}) LIKE ANY (:{token}) THEN :{token}_label')
        expression = 'CASE ' + ' '.join(cases) + " ELSE 'Other' END"
        category_filter = f'AND (lower(c.category)=lower(:category) OR lower({expression})=lower(:category))'
        params['category'] = category
    contains = ''
    if contains_platform:
        params['contains'] = contains_platform
        contains = 'AND bool_or(slug=:contains)'
    history_join = ''
    drop = '0'
    if sort == 'biggest_drop':
        history_join = """LEFT JOIN LATERAL (
            SELECT h.selling_price FROM price_history h
            WHERE ok AND h.store_listing_id=a.id AND h.product_id=a.canonical_product_id
              AND h.platform_id=a.platform_id AND h.location=a.location AND h.store_id=a.store_id
              AND h.is_synthetic=false AND h.data_status='LIVE' AND h.source_type IN ('LIVE','AUTHORIZED_API')
              AND h.source_platform=a.slug AND h.imported_at>=h.observed_at
              AND h.observed_at>=:history_cutoff AND h.observed_at<a.observed_at
              AND h.selling_price>0 AND h.selling_price<'Infinity'::float8
              AND round(h.selling_price::numeric,2)<>a.price
            ORDER BY h.observed_at DESC,h.id DESC LIMIT 1
        ) old ON true"""
        params['history_cutoff'] = now-timedelta(days=1)
        drop = 'greatest(0,max(round(old.selling_price::numeric,2)-a.price))'
    orders = {
        'most_stores': 'stores DESC, low ASC NULLS LAST, saving DESC',
        'lowest_price': 'low ASC NULLS LAST', 'most_savings': 'saving DESC, mrp_saving DESC, low ASC NULLS LAST',
        'recent': 'seen DESC NULLS LAST', 'biggest_drop': 'drop_amount DESC',
    }
    tier_filter = """AND l.id = ANY(ARRAY(
        SELECT unnest(array_agg(id)) FROM store_listings
        WHERE data_status='LIVE' AND identity_key<>'' GROUP BY identity_key COLLATE "C"
        HAVING count(*)>=:required))"""
    leader_product = "JOIN canonical_products c ON c.id=leader.canonical_product_id" if category_filter else ""
    sql = f"""
        WITH latest AS (
            SELECT DISTINCT ON (l.platform_id,l.platform_uid,l.location,l.store_id)
                   l.id,l.canonical_product_id,l.platform_id,l.platform_uid,l.location,l.store_id,
                   l.observed_at,l.in_stock,p.internal_code AS slug,
                   coalesce(nullif(l.identity_key,''),'?'||l.id) COLLATE "C" AS match,
                   CASE WHEN l.current_selling_price>0 AND l.current_selling_price<'Infinity'::float8
                        THEN round(l.current_selling_price::numeric,2) END AS price,
                   CASE WHEN l.current_mrp>0 AND l.current_mrp<'Infinity'::float8
                        THEN round(l.current_mrp::numeric,2) END AS mrp,
                   (l.identity_key<>'' AND l.location_verified AND coalesce(l.store_id,'')<>''
                    AND l.observed_at<>l.imported_at AND l.in_stock IS NOT NULL) AS verified {search_column}
            FROM store_listings l JOIN platforms p ON p.id=l.platform_id
            {product_join}
            WHERE {' AND '.join(filters)} {{tier_filter}}
            ORDER BY l.platform_id,l.platform_uid,l.location,l.store_id,l.observed_at DESC,l.id DESC
        ), candidates AS (
            SELECT *, (verified AND price IS NOT NULL AND
                count(*) OVER (PARTITION BY location,match,platform_id)=1) AS ok FROM latest
        ), grouped AS (
            SELECT array_agg(a.id ORDER BY a.id) AS ids, min(a.id) AS first_id,
                   count(*) FILTER (WHERE ok) AS stores,
                   min(price) FILTER (WHERE ok AND in_stock) AS low,
                   coalesce(max(price) FILTER (WHERE ok AND in_stock)-min(price) FILTER (WHERE ok AND in_stock),0) AS saving,
                   greatest(0,max(mrp-price) FILTER (WHERE ok AND in_stock)) AS mrp_saving,
                   max(a.observed_at) AS seen, {drop} AS drop_amount
            FROM candidates a {history_join}
            GROUP BY a.location,a.match
            HAVING (:required=1 OR count(*) FILTER (WHERE ok)>=:required) {contains} {search_group}
        )
        SELECT ids FROM grouped JOIN store_listings leader ON leader.id=first_id
        {leader_product} WHERE true {category_filter}
        ORDER BY {orders[sort]}, leader.raw_title COLLATE "C", leader.canonical_product_id, first_id LIMIT :limit OFFSET :skip
    """
    # Old installations can serve their existing data before running the source-key backfill.
    if db.execute(text("SELECT EXISTS(SELECT FROM store_listings WHERE data_status='LIVE' AND identity_key IS NULL)")).scalar():
        return None
    if required == 1 and sort == 'most_stores':
        # Any page filled by multi-store groups is already the exact requested page.
        page = [ids for ids, in db.execute(text(sql.format(tier_filter=tier_filter)), {**params, 'required': 2})]
        if len(page) == limit:
            return page
    return [ids for ids, in db.execute(text(sql.format(tier_filter=tier_filter if required > 1 else '')), params)]
