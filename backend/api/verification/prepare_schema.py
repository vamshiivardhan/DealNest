"""Add nullable source-evidence columns only; never backfill historical evidence."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from db.database import engine
from sqlalchemy import text
columns={
 'store_listings':{'source_brand':'VARCHAR(100)','source_quantity':'VARCHAR(100)',
                   'store_id':'VARCHAR(100)','location_verified':'BOOLEAN'},
 'price_history':{'location':'VARCHAR(100)','store_id':'VARCHAR(100)'},
}
with engine.begin() as connection:
    for table,fields in columns.items():
        for column,kind in fields.items():
            connection.execute(text(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}'))
print('Six nullable evidence columns prepared. No row values backfilled.')
