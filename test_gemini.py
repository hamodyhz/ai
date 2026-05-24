import os
from dotenv import load_dotenv
from google import genai
import base64

load_dotenv()
key = os.getenv('GEMINI_API_KEY')
if key:
    print(f"Testing key: {key[:10]}...")
else:
    print("No GEMINI_API_KEY found!")

try:
    client = genai.Client(api_key=key)
    response = client.models.generate_content(
        model='gemini-2.0-flash',
        contents='Say hello in Iraqi Arabic'
    )
    print(f"Response: {response.text}")
except Exception as e:
    print(f"Error: {e}")
