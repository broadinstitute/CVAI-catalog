## Enviornment Variables

Mode & Paths
- FLASK_ENV=development or production
- DATABASE_PATH=databases/cardio_catalog.db
- DB_VERSION_MAJOR=1 (major version shown in the catalog footer; bump manually on a real re-launch, see scripts/add_db_versioning.py)

Bucket Info (this is for the development bucket)
- B2_ENDPOINT_URL=https://s3.us-east-005.backblazeb2.com
- B2_KEY_ID=
- B2_APP_KEY=
- B2_BUCKET_NAME=CVAI-development

Secrets & Credentials
- SECRET_KEY
- ADMIN_USERNAME
- ADMIN_PASSWORD_HASH

## Development/Deployment

Run Flask development server with `flask run --debug`
Deploy to vercel preproduction preview with `vercel --prod`