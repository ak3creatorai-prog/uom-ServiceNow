import os
import getpass
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

url = os.environ["SUPABASE_URL"]
key = os.environ["SUPABASE_SECRET_KEY"]

supabase = create_client(url, key)

user_id = input("Enter Supabase Auth User UUID: ").strip()
new_password = getpass.getpass("Enter new password: ")

response = supabase.auth.admin.update_user_by_id(
    user_id,
    {"password": new_password}
)

print("Password updated successfully.")