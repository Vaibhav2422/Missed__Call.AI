"""Quick test script to verify OpenAI API is working"""
import os
from dotenv import load_dotenv
import openai

# Load environment variables
load_dotenv()

api_key = os.getenv("OPENAI_API_KEY", "")

if not api_key or api_key == "your_openai_api_key_here":
    print("❌ ERROR: OPENAI_API_KEY not set in .env file")
    print("Please create a .env file with: OPENAI_API_KEY=sk-your-key-here")
    exit(1)

print(f"✅ API Key found: {api_key[:10]}...")

# Try to use OpenAI
try:
    # Try new SDK first
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        print("✅ Using new OpenAI SDK")
        
        response = client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": "Say 'Hello, OpenAI is working!' in one sentence."}
            ],
            max_tokens=50
        )
        result = response.choices[0].message.content
        print(f"✅ OpenAI API Response: {result}")
        
    except ImportError:
        # Fall back to old SDK
        print("✅ Using old OpenAI SDK")
        openai.api_key = api_key
        
        response = openai.ChatCompletion.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": "Say 'Hello, OpenAI is working!' in one sentence."}
            ],
            max_tokens=50
        )
        result = response.choices[0].message["content"]
        print(f"✅ OpenAI API Response: {result}")
        
except Exception as e:
    print(f"❌ ERROR: OpenAI API call failed: {str(e)}")
    print(f"Error type: {type(e).__name__}")
    exit(1)

print("\n✅ OpenAI API is working correctly!")
print("The issue might be in the backend code. Check the backend logs for errors.")
