from flask import Flask, render_template, request, abort, url_for
from werkzeug.exceptions import HTTPException
import sqlite3
import os

app = Flask(__name__)

DATABASE_PATH = os.environ.get('DATABASE_PATH', os.path.join('databases', 'cardio_catalog.db'))
R2_ACCESS_KEY = os.environ.get('R2_ACCESS_KEY')


@app.route('/')
def serve_home():
    return render_template(os.path.join('public', 'index.jinja'), title='Home')


# Each filterable dimension is now two-level: a broad "*_groups" table (what the
# user actually filters by, shown in the dropdowns) sits over a narrow lookup
# table (the detailed tags attached to models). Filtering by a broad group means
# "model carries some narrow tag belonging to that group".
FILTER_DIMENSIONS = [   # (group table, display name, color, group ref id, narrow table)
    ('clinical_target_groups', 'Clinical Target', "#c8825e", 'clinical_target_group_id', 'clinical_targets'),
    ('modality_groups',        'Modality',        "#c3aa5a", 'modality_group_id',        'modalities'),
    ('architecture_groups',    'Architecture',    "#7cb06d", 'architecture_group_id',    'architectures'),
    ('framework_groups',       'Framework',       "#63b1a4", 'framework_group_id',       'frameworks'),
    ('task_type_groups',       'Task Type',       "#6c7ec2", 'task_type_group_id',       'task_types'),
    ('license_groups',         'License',         "#9d76c4", 'license_group_id',         'licenses'),
]


def make_base_filters(con, cur):
    filter_tables = FILTER_DIMENSIONS

    filters_auto = []
    for group_table, display_name, color, group_ref_id, narrow_table in filter_tables:
        # the broad groups are the tags sent to the template as dropdown options
        cur.execute(f'SELECT {group_ref_id}, name FROM {group_table} ORDER BY sort_order ASC, name ASC')
        group_options = cur.fetchall()

        # (real group id as the option value, broad group name as the label)
        filter_options_formatted = [(group_id, group_name) for group_id, group_name in group_options]

        filter = [
            group_table, # broad group table name (also the query-string field name)
            display_name, # filter display name
            False, # not a slider (sliders not implemented yet so all are false)
            filter_options_formatted, # broad group options
            0, # default option, 0 = 'Any'
            color
        ]

        filters_auto.append(filter)
        # print(filter)
    return filter_tables, filters_auto


# Columns that exist directly on the 'models' table
DIRECT_COLUMNS = ['architecture_id', 'framework_id', 'license_id']

# Many-to-many narrow tags aren't linked to models via a table named after
# themselves - they go through a separate junction table.
JUNCTION_TABLES = {
    'modality_id': 'model_modalities',
    'clinical_target_id': 'outputs',
    'task_type_id': 'outputs',
}


def is_excluded_tag(name):
    # "Other" / "Unknown" tags are catch-all placeholders, not meaningful tags
    if not name:
        return True
    lname = name.lower()
    return 'other' in lname or 'unknown' in lname


def get_model_tags(con, cur, model_ids):
    if not model_ids:
        return {}

    dict_cur = con.cursor()
    dict_cur.row_factory = sqlite3.Row

    placeholders = ','.join(['?'] * len(model_ids))
    tags_by_model = {model_id: [] for model_id in model_ids}

    for group_table, display_name, color, group_ref_id, narrow_table in FILTER_DIMENSIONS:
        narrow_pk = group_ref_id.replace('_group_id', '_id')

        if narrow_pk in DIRECT_COLUMNS:
            dict_cur.execute(
                f'SELECT models.model_id AS model_id, {narrow_table}.name AS name, {narrow_table}.{group_ref_id} AS group_id '
                f'FROM models JOIN {narrow_table} ON models.{narrow_pk} = {narrow_table}.{narrow_pk} '
                f'WHERE models.model_id IN ({placeholders})',
                model_ids
            )
        else:
            junction_table = JUNCTION_TABLES[narrow_pk]
            dict_cur.execute(
                f'SELECT DISTINCT {junction_table}.model_id AS model_id, {narrow_table}.name AS name, {narrow_table}.{group_ref_id} AS group_id '
                f'FROM {junction_table} JOIN {narrow_table} ON {junction_table}.{narrow_pk} = {narrow_table}.{narrow_pk} '
                f'WHERE {junction_table}.model_id IN ({placeholders})',
                model_ids
            )

        for row in dict_cur.fetchall():

            if is_excluded_tag(row['name']):
                continue
            print(f'SELECT name FROM {group_table} WHERE {group_ref_id.replace('_group_id', '_id')}={row['group_id']}')
            tags_by_model[row['model_id']].append({
                'name': row['name'],
                'color': color,
                'category': display_name,
                'group_table': group_table,
                'group_id': row['group_id'],
                'group_name': cur.execute(f'SELECT name FROM {group_table} WHERE {group_ref_id}={row['group_id']}').fetchall()[0][0]
            })

    return tags_by_model


def search_db(con, cur, filters):
    # Set row factory so Jinja can access columns by name (e.g., model['name'] or model.name)
    con.row_factory = sqlite3.Row
    dict_cur = con.cursor()

    group_predicates = {}

    for group_table in filters: # dict of group_table: (group_id, group_ref_id_col, narrow_table)
        group_id, group_ref_id_col, narrow_table = filters[group_table]
        narrow_pk = group_ref_id_col.replace('_group_id', '_id') # e.g. modality_group_id -> modality_id

        dict_cur.execute(f'SELECT {narrow_pk} FROM {narrow_table} WHERE {group_ref_id_col} = ?', (group_id,))
        narrow_ids = [row[0] for row in dict_cur.fetchall()]

        # Store as a tuple key to easily retrieve the PK column name later
        group_predicates[(narrow_table, narrow_pk)] = narrow_ids

    # Base query
    query = "SELECT * FROM models WHERE 1=1"
    params = []

    for (narrow_table, narrow_pk), narrow_ids in group_predicates.items():
        if not narrow_ids:
            # A filter group was selected, but it has no narrow tags linked to it. Matches nothing.
            query += " AND 0=1"
            continue

        placeholders = ','.join(['?'] * len(narrow_ids))

        if narrow_pk in DIRECT_COLUMNS:
            # 1-to-many relationship: filter directly on the models table
            query += f" AND {narrow_pk} IN ({placeholders})"
            params.extend(narrow_ids)
        else:
            # Many-to-many relationship: requires checking a junction table
            junction_table = JUNCTION_TABLES[narrow_pk]
            query += f" AND EXISTS (SELECT 1 FROM {junction_table} jt WHERE jt.model_id = models.model_id AND jt.{narrow_pk} IN ({placeholders}))"
            params.extend(narrow_ids)

    query += " ORDER BY date_added DESC, name ASC"

    print(query)

    # print("Executing Query:", query)
    # print("Params:", params)

    dict_cur.execute(query, params)
    models = dict_cur.fetchall()

    return models




@app.route('/catalog', methods=['GET'])
def serve_catalog():
    # print(os.environ.get('FLASK_ENV'))

    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()

    filter_data, filters = make_base_filters(con, cur)

    filter_tables = [x[0] for x in filter_data]

    # print(request.form['searchbar'])

    query_filters = {}

    num_filters = 0

    for i, filter in enumerate(filters):
        if filter[0] in filter_tables:
            try: # formatting for the jinja template 
                # print(request.args[filter[0]])
                filter[4] = int(request.args[filter[0]]) # set new default value based on user selection
                if filter[4] > 0: num_filters += 1
            except KeyError:
                pass

            # making dictionary of active filters for search query
            if filter[4] != 0: # if active filter index is not 0, meaning it has a filter applied
                # print(f'filter: {filter[0]} of #{filter[4]}')
                # (selected broad group id, group ref id column, narrow lookup table)
                query_filters[filter[0]] = (filter[4], filter_data[i][3], filter_data[i][4])

    try:
        search_term = request.args['search_term']
    except KeyError:
        search_term = ''

    # print(filters[i])

    print(query_filters)

    if num_filters == 1:
        num_filters = '1 filter'
    elif num_filters == 0:
        num_filters = 'No filters'
    else:
        num_filters = f'{num_filters} filters'

    models = search_db(con, cur, query_filters)
    print(models)

    model_tags = get_model_tags(con, cur, [model['model_id'] for model in models])

    # Clicking a tag should re-filter by that tag's category while keeping every other
    # currently-applied filter/search term untouched.
    current_args = request.args.to_dict()
    for tags in model_tags.values():
        for tag in tags:
            tag_args = {**current_args, tag['group_table']: tag['group_id']}
            tag['url'] = url_for('serve_catalog', **tag_args)

    return render_template(os.path.join('public', 'catalog.jinja'), title='Catalog', main_filters=filters, num_filters=num_filters, search_term=search_term, models=models, model_tags=model_tags)






@app.errorhandler(404)
def page_not_found(e):
    return render_template(os.path.join('public', '404.jinja')), 404