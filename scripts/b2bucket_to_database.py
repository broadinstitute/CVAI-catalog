import sqlite3
import boto3
import os
import pathlib
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from storage import determine_file_info

# ==========================================
# Configuration
# ==========================================
DB_PATH = os.environ.get('DATABASE_PATH', 'databases/cardio_catalog.db')

# Backblaze B2 credentials (using S3-compatible API)
B2_ENDPOINT_URL = os.environ.get('B2_ENDPOINT_URL')
B2_KEY_ID = os.environ.get('B2_KEY_ID')
B2_APP_KEY = os.environ.get('B2_APP_KEY')
B2_BUCKET_NAME = os.environ.get('B2_BUCKET_NAME')

# print(B2_KEY_ID, B2_APP_KEY)

# ==========================================
# Main Execution
# ==========================================
def main():
    # 1. Connect to B2
    print(f"Connecting to Backblaze B2 at {B2_ENDPOINT_URL}...")
    s3_client = boto3.client(
        's3',
        endpoint_url=B2_ENDPOINT_URL,
        aws_access_key_id=B2_KEY_ID,
        aws_secret_access_key=B2_APP_KEY
    )

    # 2. Connect to Database and get Model Mapping
    print(f"Connecting to database {DB_PATH}...")
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # Create a mapping of model_key -> model_id
    cursor.execute("SELECT model_id, model_key FROM models WHERE model_key IS NOT NULL")
    model_mapping = {row[1]: row[0] for row in cursor.fetchall()}
    print(f"Found {len(model_mapping)} models in the database.")

    # 3. Scan the B2 Bucket
    print(f"Scanning bucket: {B2_BUCKET_NAME}...")
    paginator = s3_client.get_paginator('list_objects_v2')
    
    files_to_insert = []
    unmatched_files = []

    for page in paginator.paginate(Bucket=B2_BUCKET_NAME):
        if 'Contents' not in page:
            continue
            
        for obj in page['Contents']:
            file_key = obj['Key']
            size_bytes = obj['Size']
            # B2 ETags are usually MD5 hashes, wrapped in quotes
            checksum = obj.get('ETag', '').strip('"') 
            
            # Extract the filename without extension to match the model_key
            # E.g., "folder/ppg-af-deepbeat-torres-soto-2020.pt" -> "ppg-af-deepbeat-torres-soto-2020"
            path_obj = pathlib.Path(file_key)
            model_key_guess = path_obj.stem
            
            if model_key_guess in model_mapping:
                model_id = model_mapping[model_key_guess]
                file_type, file_format = determine_file_info(path_obj.name)
                storage_path = f"s3://{B2_BUCKET_NAME}/{file_key}"
                
                files_to_insert.append((
                    model_id,
                    file_type,
                    file_format,
                    size_bytes,
                    storage_path,
                    checksum
                ))
            else:
                unmatched_files.append(file_key)

    # 4. Insert into Database
    if files_to_insert:
        print(f"Inserting {len(files_to_insert)} file records into 'model_files'...")
        insert_sql = """
            INSERT INTO model_files (model_id, file_type, file_format, size_bytes, storage_path, checksum)
            VALUES (?, ?, ?, ?, ?, ?)
        """
        cursor.executemany(insert_sql, files_to_insert)
        conn.commit()
        print("Insert complete.")
    else:
        print("No matching files found to insert.")

    # 5. Report Unmatched Files
    if unmatched_files:
        print(f"\nWarning: Found {len(unmatched_files)} files in B2 that did not match any model_key in the DB:")
        for uf in unmatched_files[:5]:
            print(f"  - {uf}")
        if len(unmatched_files) > 5:
            print("  - ...")

    conn.close()

if __name__ == "__main__":
    main()