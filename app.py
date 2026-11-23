from flask import Flask, render_template, request, abort, url_for, redirect, session
from werkzeug.exceptions import HTTPException
from botocore.client import Config
from rapidfuzz import fuzz, utils
from urllib.parse import urlparse
from werkzeug.security import check_password_hash
import sqlite3
import boto3
import os

from db import ( # functions to acess/parse database
    DATABASE_PATH, KEY_ID, APP_KEY, BUCKET_NAME, BUCKET_ENDPOINT_URL,
    FILTER_DIMENSIONS, SLIDER_DIMENSIONS, DIRECT_COLUMNS, JUNCTION_TABLES,
    get_model_tags, get_model_paper_years, get_model_detail, get_model_subject_sums,
    get_db_version, get_model_eval_levels, get_model_data_scores,
    get_model_test_subject_sums, get_model_metric_counts
)
from submit import submit_bp # flask blueprint for model submission
from admin import admin_bp # flask blueprint for admin login+dashboard
from security import generate_csrf_token, validate_csrf_token

base_dir = os.path.dirname(os.path.abspath(__file__))
template_dir = os.path.join(base_dir, 'templates')

app = Flask(__name__, template_folder=template_dir)


app.secret_key = os.environ.get('SECRET_KEY', 'dev-insecure-secret-key-change-in-prod')
app.config['MAX_CONTENT_LENGTH'] = int(os.environ.get('MAX_UPLOAD_SIZE_BYTES', 2 * 1024 ** 3)) # allow large file uploads for model weights



app.register_blueprint(submit_bp)
app.register_blueprint(admin_bp)


# ============================================================================
# Site-wide feedback password gate. Separate from (and sits in front of) the
# admin login - if FEEDBACK_PASSWORD_HASH is unset/blank, this is a complete
# no-op and nothing is protected. When set, every page (including /admin)
# requires this shared password first, via its own session flag.
# ============================================================================

FEEDBACK_PASSWORD_HASH = os.environ.get('FEEDBACK_PASSWORD_HASH', '').strip()

# Endpoints reachable without the feedback password, even when the gate is on -
# the login page itself (or its CSS/JS would 404-redirect-loop) and static files.
FEEDBACK_EXEMPT_ENDPOINTS = {'feedback_login', 'static'}


@app.before_request
def require_feedback_password():
    if not FEEDBACK_PASSWORD_HASH:
        return  # feature disabled entirely - don't protect anything

    if session.get('feedback_access'):
        return  # already unlocked this session

    if request.endpoint in FEEDBACK_EXEMPT_ENDPOINTS:
        return

    return redirect(url_for('feedback_login', next=request.path))


@app.route('/feedback-login', methods=['GET', 'POST'])
def feedback_login():
    error = None

    if request.method == 'POST':
        if not validate_csrf_token(request.form.get('csrf_token')):
            abort(400, description='Invalid or expired form submission. Please refresh and try again.')

        password = request.form.get('password', '')
        if FEEDBACK_PASSWORD_HASH and check_password_hash(FEEDBACK_PASSWORD_HASH, password):
            session['feedback_access'] = True
            next_path = request.args.get('next') or url_for('serve_home')
            return redirect(next_path)

        error = 'Incorrect password.'

    return render_template(
        'main/feedback_login.jinja',
        title='Feedback Login',
        error=error,
        csrf_token=generate_csrf_token(),
    )


@app.route('/feedback-logout')
def feedback_logout():
    # Not linked anywhere - dev-only convenience for clearing feedback access
    # without clearing the whole session (e.g. while also logged into /admin).
    session.pop('feedback_access', None)
    return redirect(url_for('feedback_login'))


@app.route('/')
def serve_home():
    show_submission = (os.environ.get('FLASK_ENV', 'development') != 'preview')
    # print(show_submission)
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()

    cur.execute('SELECT COUNT(*) FROM modalities')
    modality_count = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM models WHERE status = 'approved'")
    model_count = cur.fetchone()[0]

    cur.execute('SELECT COUNT(*) FROM clinical_targets')
    target_count = cur.fetchone()[0]

    stats = {
        'Unique Modalities': modality_count,
        'Public Models': model_count,
        'Diseases & Traits': target_count
    }
    return render_template('main/index.jinja', title='Home', homepage_stats=stats, show_submission=show_submission)

@app.route('/about')
def serve_about_page():
    show_submission = (os.environ.get('FLASK_ENV', 'development') != 'preview')
    return render_template('main/about.jinja', title='Included Models', show_submission=show_submission)


def make_base_filters(con, cur):
    filter_tables = FILTER_DIMENSIONS
    slider_tables = SLIDER_DIMENSIONS

    # excluded_filter_options = ['Recurrent', 'Graph Neural Network', 'JAX', 'Other / Interop', 'Open — Attribution']   OUTDATED (made for 50 models)
    excluded_filter_options = ['JAX', 'Other / Interop', 'Other Conditions', 'Other']    # FOR 100 MODEL CATALOG
    # very janky way to exclude filter options that don't make sense/have no models.
    # 'Other' removes it from both archetecture + license filters, but doesn't really make sense to have (and only a few models appear)

    filters_auto = []
    for group_table, display_name, color, group_ref_id, narrow_table in filter_tables:
        # the broad groups are the tags sent to the template as dropdown options
        cur.execute(f'SELECT {group_ref_id}, name FROM {group_table} ORDER BY sort_order ASC, name ASC')
        group_options = cur.fetchall()


        # (real group id as the option value, broad group name as the label)
        filter_options_formatted = [((group_id, group_name) if group_name not in excluded_filter_options else ('','')) for group_id, group_name in group_options]

        filter = [
            group_table, # broad group table name (also the query-string field name)
            display_name, # filter display name
            'select', # not a slider (sliders not implemented yet so all are false)
            filter_options_formatted, # broad group options
            0, # default option, 0 = 'Any'
            color
        ]

        filters_auto.append(filter)

        # print(filter)
    return filter_tables, filters_auto, slider_tables


def search_db(con, cur, filters):
    # Set row factory so Jinja can access columns by name (e.g., model['name'] or model.name)
    con.row_factory = sqlite3.Row
    dict_cur = con.cursor()

    group_predicates = {}

    for group_table in filters: # dict of group_table: (group_id, group_ref_id_col, narrow_table)
        group_id, group_ref_id_col, narrow_table = filters[group_table]
        narrow_pk = group_ref_id_col.replace('_group_id', '_id') # modality_group_id -> modality_id to get precise tags

        dict_cur.execute(f'SELECT {narrow_pk} FROM {narrow_table} WHERE {group_ref_id_col} = ?', (group_id,))
        narrow_ids = [row[0] for row in dict_cur.fetchall()]

        # Store as a tuple key to easily retrieve the PK column name later
        group_predicates[(narrow_table, narrow_pk)] = narrow_ids

    # Base query
    query = "SELECT * FROM models WHERE status = 'approved'"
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

def quadratic_score(score):
    # scales scores to be better (reduces random noise scores)
    return (score ** 2) / 100


# Catalog cards show at most this many tags per category; the rest sit behind a "+N more" chip.
TAGS_PER_CATEGORY = 2

def is_umbrella_tag(name):
    # Tags that summarize a crowded category, so they're worth keeping visible when it's capped.
    return name == 'Multimodal' or name.startswith('General Purpose')

def order_and_cap_tags(tags, current_args):
    """Reorder a card's tags within each category (tags matching an active filter
    first, then umbrella tags, then the rest) and mark any past TAGS_PER_CATEGORY
    as hidden. Display-only: every tag stays in the list, so nothing is lost."""
    by_category = {}
    for tag in tags:  # dicts keep insertion order, so categories stay in filter order
        by_category.setdefault(tag['category'], []).append(tag)

    ordered = []
    for category_tags in by_category.values():
        for tag in category_tags:
            tag['active'] = str(current_args.get(tag['group_table'])) == str(tag['group_id'])
        category_tags.sort(key=lambda tag: (not tag['active'], not is_umbrella_tag(tag['name'])))  # stable: ties keep order
        for i, tag in enumerate(category_tags):
            tag['hidden'] = i >= TAGS_PER_CATEGORY and not tag['active']  # filtered-for tags always show
        ordered.extend(category_tags)
    return ordered


@app.route('/catalog', methods=['GET'])
def serve_catalog():
    # print(os.environ.get('FLASK_ENV'))

    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()

    filter_data, filters, sliders = make_base_filters(con, cur)

    filter_tables = [x[0] for x in filter_data]

    # print(request.form['searchbar'])

    query_filters = {}

    num_filters = 0

    current_args = request.args.to_dict()

    int_filters = [x[0] for x in FILTER_DIMENSIONS] # filters that need to have int values
    int_filters.extend([x[0] for x in sliders])
    # print(int_filters)

    for arg in current_args:
        if (not str(current_args[arg]).isdigit()) and (arg in int_filters):
            # print(arg)
            return abort(400)

    for i, filter in enumerate(filters):
        if filter[0] in filter_tables:
            try: # formatting for the jinja template 
                # print(request.args[filter[0]])
                filter[4] = int(request.args[filter[0]]) # set new default value based on user selection
                if filter[4] > 0:
                    num_filters += 1
            except KeyError:
                pass

            # making dictionary of active filters for search query
            if filter[4] != 0: # if active filter index is not 0, meaning it has a filter applied
                # print(f'filter: {filter[0]} of #{filter[4]}')
                # (selected broad group id, group ref id column, narrow lookup table)
                query_filters[filter[0]] = (filter[4], filter_data[i][3], filter_data[i][4])
                
        
                new_args = {**current_args, filter[0]: 0}
                
                filter.append(url_for('serve_catalog', **new_args))

    slider_vals = []
    for slider in sliders:
        slider_name = slider[0]

        


        try:
            min_val = request.args[f'{slider_name}_min']
        except KeyError:
            min_val = str(slider[2])

        try:
            max_val = request.args[f'{slider_name}_max']
        except KeyError:
            max_val = str(slider[3])

        if not min_val.isdigit() or not max_val.isdigit():
            abort(400)

        min_val = int(min_val)
        max_val = int(max_val)


        if not (min_val == slider[2] and max_val == slider[3]): # if active filter index is not 0, meaning it has a filter applied
            new_args = {**current_args, f'{slider_name}_min': slider[2], f'{slider_name}_max': slider[3]}
            
            reset_url = url_for('serve_catalog', **new_args)

            num_filters += 1
        else:
            reset_url = None



        
        slider_vals.append({
            'name': slider_name,
            'min': min_val,
            'max': max_val,
            'reset_url': reset_url,
        })

    

    try:
        search_term = request.args['search_term']
    except KeyError:
        search_term = ''
        
    try:
        availability = request.args['availability']
        if availability in ['0', '1', '2']:
            availability = int(availability)
        else:
            availability = 0
    except KeyError:
        availability = 0
    
    try:
        validation = request.args['validation']
        if validation in ['0', '2']:
            validation = int(validation)
        else:
            validation = 0
    except KeyError:
        validation = 0

    

    

    # print(filters[i])

    # print(query_filters)

    if num_filters == 1:
        num_filters = '1 filter'
    elif num_filters == 0:
        num_filters = 'No filters'
    else:
        num_filters = f'{num_filters} filters'

    models = search_db(con, cur, query_filters)
    # print(models)

    models_availability_filtered = []

    print('a:', availability)

    model_subject_sums = {} # dict mapping a model id to its subject sum

    model_ids = [model['model_id'] for model in models]
    model_eval_levels = get_model_eval_levels(con, model_ids) # 'external' | 'temporal' | 'internal' | 'unclassified' | 'none'
    subject_sums = get_model_subject_sums(con, model_ids) # link-level counts, not dataset totals

    for model in models:
        if availability == 1 and not model['code_url']:
            print('skipped', model['name'])
            continue
        elif availability == 2 and not model['model_url']:
            print('skipped', model['name'])
            continue
        
        if validation == 2 and model_eval_levels[model['model_id']] != 'external':
            continue

        subject_sum = subject_sums[model['model_id']]
        if subject_sum < slider_vals[0]['min'] or subject_sum > slider_vals[0]['max']: # slider_vals[0] is the subjects slider, as it is first in the SLIDER_DIMENSIONS list
            print('skipped from slider vals:', subject_sum)
            continue
        

        model_subject_sums[model['model_id']] = f"{subject_sum:,}"

        models_availability_filtered.append(model)

    print(f'total models: {len(models)}    avail filtered models: {len(models_availability_filtered)}')

    models = models_availability_filtered

    # print(model_subject_sums)
            

    # Tags/paper years must be gathered before scoring/sorting below, since the
    # tags feed into the search score itself (and get reordered to match afterward).
    model_tags = get_model_tags(con, cur, [model['model_id'] for model in models])
    model_paper_years = get_model_paper_years(con, cur, [model['model_id'] for model in models])

    if search_term:
        models_searched_for = []
        for model in models:
            # 1. Calculate the raw scores (0 to 100) using token sets
            name_score = fuzz.token_set_ratio(search_term, model['name'], processor=utils.default_process)
            org_score = fuzz.token_set_ratio(search_term, model['creator_org'], processor=utils.default_process)
            desc_score = fuzz.token_set_ratio(search_term, model['description'], processor=utils.default_process)

            # Tags are combined into a single space-separated string and scored
            tags_string = ' '.join(tag['name'] for tag in model_tags.get(model['model_id'], []))
            tags_score = fuzz.partial_token_set_ratio(search_term, tags_string, processor=utils.default_process) if tags_string else 0

            model_id_score = fuzz.ratio(str(search_term.lstrip('0')), str(model['model_id']), processor=utils.default_process)

            # 2. Apply field-level multipliers for DisMax 
            weighted_name = name_score * 1.0                  # Priority 1 (Weight 6)
            weighted_org = org_score * 0.85                   # Priority 2 (Weight 5)
            weighted_tags = quadratic_score(tags_score) * 0.75   # Priority 3 (Weight 4)
            weighted_desc = quadratic_score(desc_score) * 0.60   # Priority 4 (Weight 3)

            weighted_model_id_score = quadratic_score(model_id_score) * 0.95

            # 3. base score is single best field 
            best_score = max(weighted_name, weighted_org, weighted_tags, weighted_desc, weighted_model_id_score)

            # 4. weight added from other fields 
            total_score = best_score + ((weighted_name + weighted_org + weighted_tags + weighted_desc - best_score) * 0.2)

            # force exact model id matches to show first
            if str(search_term.lstrip('0')) == str(model['model_id']):
                total_score = 2000

            # TEST search results
            # if model['name'] in ['ECG2AF', "Multilabel CNN for Atrial Fibrosis Assessment (CemrgApp)"]:
            #     print(f'\n>>>  model: {model["name"]}  final score: {total_score:.2f}')
            #     print(f'   >  name: {model["name"]}  | raw: {name_score} | weighted: {weighted_name:.2f}')
            #     print(f'   >  org: {model["creator_org"]}  | raw: {org_score} | weighted: {weighted_org:.2f}')
            #     print(f'   >  tags: {tags_string}  | raw: {tags_score} | weighted: {weighted_tags:.2f}')
            #     print(f'   >  desc: {model["description"][:50]}... | raw: {desc_score} | weighted: {weighted_desc:.2f}\n')
            #     print(f'   >  id: {model["model_id"]} | raw: {model_id_score} | weighted: {weighted_model_id_score:.2f}\n')

            if total_score > 75:
                models_searched_for.append({
                    'model': model,
                    'score': total_score
                })
            # if model['name'] == 'ECG2AF':
            #     print(total_score)

        models_searched_for.sort(key=lambda x: x['score'], reverse=True)
        models = [result['model'] for result in models_searched_for]

        # models were re-sorted by score above; keep the tag/paper-year lookups in the same order
        model_tags = {model['model_id']: model_tags[model['model_id']] for model in models}
        model_paper_years = {model['model_id']: model_paper_years[model['model_id']] for model in models if model['model_id'] in model_paper_years}
    else:
        # No search term: show the best-documented models first (most complete
        # data, not best performance). Stable sort, so ties keep the newest-first order.
        data_scores = get_model_data_scores(con, models, model_eval_levels, subject_sums)
        models.sort(key=lambda model: data_scores[model['model_id']], reverse=True)
        models_searched_for = models



    # print(models[0])

    # Clicking a tag should re-filter by that tag's category while keeping every other
    # currently-applied filter/search term untouched.
    for model_id, tags in model_tags.items():
        for tag in tags:
            tag_args = {**current_args, tag['group_table']: tag['group_id']}
            tag['url'] = url_for('serve_catalog', **tag_args)
        model_tags[model_id] = order_and_cap_tags(tags, current_args)

    # Extra card details for the models actually shown
    shown_ids = [model['model_id'] for model in models]
    model_test_subject_sums = {model_id: f'{n:,}' for model_id, n in get_model_test_subject_sums(con, shown_ids).items() if n}
    model_metric_counts = {model_id: counts[0] for model_id, counts in get_model_metric_counts(con, shown_ids).items()}

    return render_template(
        'main/catalog.jinja',
        title='Catalog',
        main_filters=filters,
        num_filters=num_filters,

        search_term=search_term,
        availability=availability,
        validation=validation,

        sliders=sliders,
        slider_vals=slider_vals,

        models=models,
        model_tags=model_tags,
        model_paper_years=model_paper_years,
        model_subject_sums=model_subject_sums,
        model_test_subject_sums=model_test_subject_sums,
        model_metric_counts=model_metric_counts,
        model_eval_levels=model_eval_levels,
        db_version=get_db_version(con)
    )



@app.route('/catalog/<model_key>', methods=['GET'])
def serve_model_page(model_key):
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()

    detail = get_model_detail(con, model_key=model_key)
    if detail is None or detail['model']['status'] != 'approved':
        abort(404)

    model_id = detail['model']['model_id']

    # Reuse the catalog's tag builder, then point each tag at the catalog filtered
    # by that tag's broad group (same behaviour as clicking a tag on a card).
    tags = get_model_tags(con, cur, [model_id]).get(model_id, [])
    for tag in tags:
        tag['url'] = url_for('serve_catalog', **{tag['group_table']: tag['group_id']})
    # print(detail['data_groups'])

    # print(detail['data_groups'][0]['datasets'])

    return render_template(
        'main/model.jinja',
        title=detail['model']['name'],
        model=detail['model'],
        tags=tags,
        paper=detail['paper'],
        # datasets=detail['datasets'],
        data_groups=detail['data_groups'],
        performance=detail['performance'],
        outputs=detail['outputs'],
        files=detail['files'],

        input_modalities=detail['input_modalities']
    )

@app.route('/catalog/<model_key>/download', methods=['GET'])
def download_model(model_key):
    # 1. Query the database for the file location
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    
    # We target the primary 'weights' file for the model
    query = """
        SELECT mf.storage_path
        FROM model_files mf
        JOIN models m ON mf.model_id = m.model_id
        WHERE m.model_key = ? AND mf.file_type = 'weights' AND m.status = 'approved'
        LIMIT 1
    """
    cursor.execute(query, (model_key,))
    row = cursor.fetchone()
    conn.close()
    
    if not row:
        abort(404, description="Model weights not found in catalog.")
        
    storage_path = row[0]  # e.g., "s3://development/folder/model.pt"
    
    # 2. Extract the object key from the storage path
    parsed_url = urlparse(storage_path)
    object_key = parsed_url.path.lstrip('/')  # Removes leading slash: "folder/model.pt"
    
    # 3. Generate a Pre-signed URL using Boto3
    s3_client = boto3.client(
        's3',
        endpoint_url=BUCKET_ENDPOINT_URL,
        aws_access_key_id=KEY_ID,
        aws_secret_access_key=APP_KEY,
        config=Config(signature_version='s3v4') # <-- CRITICAL FOR B2
    )
    
    try:
        presigned_url = s3_client.generate_presigned_url(
            'get_object',
            Params={
                'Bucket': BUCKET_NAME,
                'Key': object_key
            },
            ExpiresIn=3600  # URL expires in 1 hour (3600 seconds)
        )
        
        # 4. Redirect the client directly to the Backblaze B2 download link
        return redirect(presigned_url)
        
    except Exception as e:
        # Log the error internally and return a 500
        # current_app.logger.error(f"Failed to generate B2 presigned URL: {e}")
        print(e)
        abort(500, description="Internal server error while generating download link.")


@app.route('/verify/<int:model_id>')
def verify_model(model_id):
    conn = sqlite3.connect(DATABASE_PATH)
    # Allows us to access columns by name (e.g., row['name'])
    conn.row_factory = sqlite3.Row
    
    # Fetch the current model
    model = conn.execute(
        'SELECT name, creator_org, license_id, code_url, model_url '
        'FROM models WHERE model_id = ?', 
        (model_id,)
    ).fetchone()
    
    if model is None:
        conn.close()
        abort(404, description="Model not found")

    license = conn.execute(f'SELECT name FROM licenses WHERE license_id={model['license_id']}').fetchone()[0]

    # Fetch the previous model_id (handling gaps)
    prev_row = conn.execute(
        'SELECT MAX(model_id) as prev_id FROM models WHERE model_id < ?', 
        (model_id,)
    ).fetchone()
    prev_id = prev_row['prev_id'] if prev_row else None

    # Fetch the next model_id (handling gaps)
    next_row = conn.execute(
        'SELECT MIN(model_id) as next_id FROM models WHERE model_id > ?', 
        (model_id,)
    ).fetchone()
    next_id = next_row['next_id'] if next_row else None

    conn.close()
    
    return render_template(
        'verify.jinja', 
        model=model, 
        current_id=model_id,
        prev_id=prev_id, 
        next_id=next_id,
        l=license
    )


# @app.errorhandler(Exception)
# def handle_http_exception(e):
#     # pass through HTTP errors
#     if isinstance(e, HTTPException):
#         return e

#     # now you're handling non-HTTP exceptions only
#     return abort(500)

@app.errorhandler(HTTPException)
def handle_exception(e):
    """Return JSON instead of HTML for HTTP errors."""
    # start with the correct headers and status code from the error
    return render_template('main/error.jinja', code=e.code, name=e.name, desc=e.description, title=f'Error {e.code}'), e.code