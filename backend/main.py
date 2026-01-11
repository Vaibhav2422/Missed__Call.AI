from fastapi import FastAPI, File, UploadFile
from pydantic import BaseModel
from typing import Optional, Dict, Any
import openai
import google.generativeai as genai
import os
from dotenv import load_dotenv
import random
import re
from datetime import datetime
import base64
from io import BytesIO
from pydub import AudioSegment
import tempfile
import speech_recognition as sr
from typing import List
import concurrent.futures
from functools import lru_cache
import logging

# Try to use newer OpenAI client if available, otherwise fall back to old API
try:
    from openai import OpenAI
    NEW_OPENAI_SDK = True
except ImportError:
    NEW_OPENAI_SDK = False

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class SMSHandler:
    """Handles SMS content extraction and analysis for missed calls"""
    
    def __init__(self):
        # Mock SMS database for MVP
        self.sms_database = {
            "9999999999": [
                {
                    "content": "OTP is 123456 for your transaction.",
                    "timestamp": "2024-01-15 14:30:00",
                    "type": "otp"
                },
                {
                    "content": "Your order #12345 has been shipped. Track at xyz.com",
                    "timestamp": "2024-01-15 13:45:00", 
                    "type": "delivery"
                }
            ],
            "8888888888": [
                {
                    "content": "Your loan application status: Approved. Contact us at 9999999999",
                    "timestamp": "2024-01-15 10:15:00",
                    "type": "finance"
                },
                {
                    "content": "EMI reminder: Pay Rs. 15000 by 15th this month.",
                    "timestamp": "2024-01-14 09:30:00",
                    "type": "finance"
                }
            ],
            "7777777777": [
                {
                    "content": "Your appointment with Dr. Sharma is confirmed for 10 AM tomorrow.",
                    "timestamp": "2024-01-15 16:20:00",
                    "type": "medical"
                },
                {
                    "content": "Lab test results ready. Please visit clinic.",
                    "timestamp": "2024-01-14 11:45:00",
                    "type": "medical"
                }
            ],
            "6666666666": [
                {
                    "content": "Your package will be delivered today between 2-4 PM.",
                    "timestamp": "2024-01-15 09:00:00",
                    "type": "delivery"
                },
                {
                    "content": "Delivery update: Your order is out for delivery.",
                    "timestamp": "2024-01-15 12:30:00",
                    "type": "delivery"
                }
            ]
        }
    
    def extract_sms_for_number(self, phone_number: str, limit: int = 2) -> Optional[List[Dict]]:
        """
        Extract SMS messages for a given phone number
        
        Args:
            phone_number: The phone number to search for
            limit: Maximum number of recent SMS to return
            
        Returns:
            List of SMS dictionaries or None if no SMS found
        """
        clean_number = self._clean_phone_number(phone_number)
        
        # Look for exact match first
        sms_list = self.sms_database.get(clean_number)
        if sms_list:
            # Return most recent SMS up to limit
            return sms_list[-limit:]
        
        # If no exact match, try to find by partial match (last 10 digits)
        for num, sms_data in self.sms_database.items():
            if num.endswith(clean_number[-10:]):
                return sms_data[-limit:]
        
        return None
    
    def _clean_phone_number(self, phone_number: str) -> str:
        """Clean phone number by removing non-digit characters"""
        return re.sub(r'\D', '', phone_number)
    
    def categorize_sms_type(self, sms_content: str) -> str:
        """
        Categorize SMS type based on content
        
        Args:
            sms_content: The SMS message content
            
        Returns:
            Category of the SMS
        """
        sms_lower = sms_content.lower()
        
        finance_keywords = ['bank', 'loan', 'emi', 'account', 'debit', 'credit', 'payment', 'balance', 'transaction', 'otp']
        delivery_keywords = ['order', 'package', 'shipment', 'delivery', 'track', 'dispatch', 'shipping']
        medical_keywords = ['appointment', 'doctor', 'clinic', 'lab', 'test', 'medical', 'hospital']
        utility_keywords = ['bill', 'electricity', 'water', 'gas', 'recharge', 'mobile']
        
        if any(keyword in sms_lower for keyword in finance_keywords):
            return 'finance'
        elif any(keyword in sms_lower for keyword in delivery_keywords):
            return 'delivery'
        elif any(keyword in sms_lower for keyword in medical_keywords):
            return 'medical'
        elif any(keyword in sms_lower for keyword in utility_keywords):
            return 'utility'
        else:
            return 'general'
    
    def extract_relevant_info(self, sms_content: str) -> Dict:
        """
        Extract relevant information from SMS content
        
        Args:
            sms_content: The SMS message content
            
        Returns:
            Dictionary with extracted information
        """
        info = {
            'amount': self._extract_amount(sms_content),
            'order_id': self._extract_order_id(sms_content),
            'tracking_info': self._extract_tracking_info(sms_content),
            'time_info': self._extract_time_info(sms_content),
            'company': self._extract_company(sms_content)
        }
        
        return {k: v for k, v in info.items() if v is not None}
    
    def _extract_amount(self, text: str) -> Optional[str]:
        """Extract monetary amounts from text"""
        amount_patterns = [
            r'Rs\.?\s*(\d+(?:,\d{3})*(?:\.\d{2})?)',
            r'INR\s*(\d+(?:,\d{3})*(?:\.\d{2})?)',
            r'₹\s*(\d+(?:,\d{3})*(?:\.\d{2})?)',
            r'amount\s*[^\d]*(\d+(?:,\d{3})*(?:\.\d{2})?)'
        ]
        
        for pattern in amount_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
    
    def _extract_order_id(self, text: str) -> Optional[str]:
        """Extract order IDs from text"""
        patterns = [
            r'order\s*#?\s*([A-Z0-9]+)',
            r'#[A-Z0-9]{6,}',
            r'order\s+id[:\s]+([A-Z0-9-]+)',
            r'ord(\d+)'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
    
    def _extract_tracking_info(self, text: str) -> Optional[str]:
        """Extract tracking numbers from text"""
        patterns = [
            r'track(?:ing)?\s*[:\s]+([A-Z0-9]+)',
            r'tracking\s+id[:\s]+([A-Z0-9]+)',
            r'[A-Z]{2}[0-9]{9}[A-Z]{2}'  # Standard tracking format
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
    
    def _extract_time_info(self, text: str) -> Optional[str]:
        """Extract time-related information"""
        patterns = [
            r'(\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?)',
            r'(today|tomorrow|morning|afternoon|evening|night)',
            r'on\s+(\w+\s+\d{1,2}(?:st|nd|rd|th)?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)'
        ]
        
        times = []
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            times.extend(matches)
        
        return ', '.join(times) if times else None
    
    def _extract_company(self, text: str) -> Optional[str]:
        """Extract company names from text"""
        # Common company indicators in Indian context
        patterns = [
            r'from\s+([A-Z][A-Za-z\s&]+)(?:\s+Pvt\.?|Ltd\.?|LLC|Inc\.?)?',
            r'by\s+([A-Z][A-Za-z\s&]+)(?:\s+Pvt\.?|Ltd\.?|LLC|Inc\.?)?',
            r'([A-Z][A-Za-z\s&]+)\s+(?:customer|service|support)'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                company = match.group(1).strip()
                # Filter out common words that aren't companies
                if len(company) > 2 and not any(word in company.lower() for word in ['the', 'and', 'or']):
                    return company
        return None

# Use the existing SMS handler instance from sms_handler module
from .sms_handler import SMSHandler

# Create an instance of the SMS handler
sms_handler = SMSHandler()

# Load environment variables
try:
    load_dotenv()
    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")
except:
    # If .env file has issues, try to get API key from environment
    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")

# Configure OpenAI client
if NEW_OPENAI_SDK and openai_api_key and openai_api_key != "your_openai_api_key_here":
    try:
        openai_client = OpenAI(api_key=openai_api_key)
        OPENAI_AVAILABLE = True
        logger.info("✅ Using new OpenAI SDK")
    except Exception as e:
        logger.error(f"Failed to initialize OpenAI client: {e}")
        OPENAI_AVAILABLE = False
        openai_client = None
elif openai_api_key and openai_api_key != "your_openai_api_key_here":
    openai.api_key = openai_api_key
    OPENAI_AVAILABLE = True
    openai_client = None
    logger.info("✅ Using old OpenAI SDK")
else:
    OPENAI_AVAILABLE = False
    openai_client = None

# Configure Gemini API
if gemini_api_key:
    try:
        genai.configure(api_key=gemini_api_key)
        GEMINI_AVAILABLE = True
        logger.info("✅ Gemini API configured and ready!")
    except Exception as e:
        logger.error(f"Failed to configure Gemini: {e}")
        GEMINI_AVAILABLE = False
else:
    GEMINI_AVAILABLE = False

if not OPENAI_AVAILABLE and not GEMINI_AVAILABLE:
    logger.warning("WARNING: No valid AI API key found. The app will run with fallback responses only.")
    logger.warning("Please set your OpenAI or Gemini API key in the .env file.")
elif OPENAI_AVAILABLE:
    logger.info("✅ OpenAI API configured and ready!")

app = FastAPI()

class MissedCallRequest(BaseModel):
    phone_number: str
    caller_label: Optional[str] = None
    call_time: Optional[str] = None
    call_frequency: Optional[int] = None
    voice_input: Optional[str] = None
    user_language: Optional[str] = "en"  # en, hi, ta, te, etc.

def mock_enrich_data(phone_number: str) -> dict:
    """Enhanced data enrichment for the phone number with better confidence scoring"""
    # Extract digits from phone number for consistent matching
    clean_number = re.sub(r'\D', '', phone_number)[-10:]  # Get last 10 digits
    
    # Define categories with patterns
    categories = {
        "bank": {
            "patterns": ["8888", "9999", "7777"],
            "label": "Bank/Financial Service",
            "confidence": "high",
            "description": "Banks, loan services, and financial institutions"
        },
        "delivery": {
            "patterns": ["6666", "5555", "4444"],
            "label": "Delivery/Logistics",
            "confidence": "high",
            "description": "Package delivery and logistics companies"
        },
        "medical": {
            "patterns": ["1234", "5678"],
            "label": "Medical/Healthcare",
            "confidence": "high",
            "description": "Hospitals, clinics, and healthcare providers"
        },
        "service": {
            "patterns": ["3333", "2222", "1111"],
            "label": "Service Provider",
            "confidence": "medium",
            "description": "General service providers"
        }
    }
    
    # Check which category matches
    for category, info in categories.items():
        if any(suffix in clean_number for suffix in info["patterns"]):
            return {
                "caller_label": info["label"],
                "category": category,
                "confidence": info["confidence"],
                "recent_calls": random.randint(1, 5),
                "call_time_pattern": "business hours" if category != "delivery" else "daytime",
                "description": info["description"],
                "is_known": True
            }
    
    # Unknown number - assign probabilistically
    patterns = [
        {"caller_label": "Unknown Business", "confidence": "low", "recent_calls": random.randint(1, 2), "category": "unknown", "is_known": False},
        {"caller_label": "Potential Customer", "confidence": "low", "recent_calls": 1, "category": "unknown", "is_known": False},
        {"caller_label": "Telemarketer", "confidence": "low", "recent_calls": random.randint(1, 4), "category": "spam", "is_known": False},
        {"caller_label": "Wrong Number", "confidence": "low", "recent_calls": random.randint(1, 3), "category": "mistake", "is_known": False}
    ]
    result = random.choice(patterns)
    result["description"] = f"Could be {result['caller_label'].lower()}"
    return result

def determine_response_state(enriched_data: dict, sms_content: Optional[list], user_input: Optional[str] = None) -> tuple:
    """
    Determine the response state based on multiple factors
    Returns (state, context_description, confidence_score)
    """
    confidence = enriched_data.get("confidence", "low")
    recent_calls = enriched_data.get("recent_calls", 0)
    is_known = enriched_data.get("is_known", False)
    
    # Calculate context signals
    has_sms = bool(sms_content)
    has_user_input = bool(user_input and len(user_input.strip()) > 5)
    has_high_confidence = confidence == "high"
    is_repeat_caller = recent_calls > 1
    
    # STATE C: STRONG_CONTEXT (3+ signals)
    signal_count = sum([has_sms, has_user_input, has_high_confidence, is_repeat_caller])
    
    if signal_count >= 3 or (has_high_confidence and (has_sms or has_user_input)):
        context_parts = [f"The caller is identified as '{enriched_data['caller_label']}'"]
        if has_sms:
            sms_texts = [sms['content'] for sms in sms_content]
            context_parts.append(f"Related SMS: {'; '.join(sms_texts[:2])}")
        if has_user_input:
            context_parts.append(f"User context: {user_input[:100]}")
        context_parts.append(f"Recent calls: {recent_calls}")
        
        return "STRONG_CONTEXT", ". ".join(context_parts), 0.85
    
    # STATE B: WEAK_CONTEXT (1-2 signals)
    elif signal_count >= 1:
        context_parts = []
        if has_high_confidence:
            context_parts.append(f"Likely a {enriched_data['caller_label'].lower()}")
        if is_repeat_caller:
            context_parts.append(f"This number has called {recent_calls} times")
        if has_sms:
            sms_texts = [sms['content'] for sms in sms_content]
            context_parts.append(f"Some SMS context available")
        if has_user_input:
            context_parts.append(f"You provided context about this call")
        
        return "WEAK_CONTEXT", ". ".join(context_parts) if context_parts else f"Limited context for {enriched_data['caller_label'].lower()}", 0.50
    
    # STATE A: NO_CONTEXT
    else:
        return "NO_CONTEXT", f"Unknown number with no additional context", 0.20

def call_openai_api(prompt: str, system_message: str = None, max_tokens: int = 500, user_language: str = "en") -> str:
    """Call OpenAI API with support for both old and new SDK versions"""
    if not OPENAI_AVAILABLE:
        raise Exception("OpenAI API not available")
    
    # Language-specific system messages
    language_instructions = {
        "en": "Respond in clear, natural English.",
        "hi": "Respond in Hindi or Hinglish (mix of Hindi and English naturally). Use Devanagari script for Hindi words.",
        "mr": "Respond in Marathi. Use Devanagari script.",
        "ta": "Respond in Tamil. Use Tamil script.",
        "te": "Respond in Telugu. Use Telugu script.",
        "ml": "Respond in Malayalam. Use Malayalam script.",
        "bn": "Respond in Bengali. Use Bengali script."
    }
    
    lang_instruction = language_instructions.get(user_language, language_instructions["en"])
    
    if system_message is None:
        system_message = f"""You are an intelligent assistant that explains missed calls in a clear, detailed, and helpful way. Provide comprehensive explanations with reasoning. Never hallucinate - if context is insufficient, clearly state so. Be respectful, concise, and actionable. {lang_instruction}"""
    else:
        # Append language instruction to existing system message
        system_message = f"{system_message} {lang_instruction}"
    
    try:
        if NEW_OPENAI_SDK and openai_client:
            # Use new OpenAI SDK (v1.0+)
            logger.info("Using new OpenAI SDK")
            response = openai_client.chat.completions.create(
                model="gpt-3.5-turbo",
                messages=[
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=max_tokens,
                temperature=0.7
            )
            return response.choices[0].message.content.strip()
        else:
            # Use old OpenAI SDK (v0.28.1)
            logger.info("Using old OpenAI SDK")
            response = openai.ChatCompletion.create(
                model="gpt-3.5-turbo",
                messages=[
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=max_tokens,
                temperature=0.7,
                timeout=30
            )
            return response.choices[0].message["content"].strip()
    except Exception as e:
        logger.error(f"OpenAI API Error: {str(e)}", exc_info=True)
        raise e

def call_gemini_api(prompt: str, user_language: str = "en") -> str:
    """Call Gemini API for AI explanation with improved error handling and language support"""
    try:
        logger.info(f"Calling Gemini API with prompt length: {len(prompt)}, language: {user_language}")
        
        # Language-specific instructions for Gemini
        language_instructions = {
            "en": "Respond in clear, natural English.",
            "hi": "Respond in Hindi or Hinglish (mix of Hindi and English naturally). Use Devanagari script for Hindi words.",
            "mr": "Respond in Marathi. Use Devanagari script.",
            "ta": "Respond in Tamil. Use Tamil script.",
            "te": "Respond in Telugu. Use Telugu script.",
            "ml": "Respond in Malayalam. Use Malayalam script.",
            "bn": "Respond in Bengali. Use Bengali script."
        }
        
        lang_instruction = language_instructions.get(user_language, language_instructions["en"])
        enhanced_prompt = f"{prompt}\n\nIMPORTANT: {lang_instruction}"
        
        # Try multiple model versions - fallback if one doesn't work
        # Using latest available models with this API key
        models_to_try = ['gemini-2.0-flash-exp', 'gemini-2.5-flash', 'gemini-2.0-flash', 'gemini-1.5-pro', 'gemini-pro']
        
        for model_name in models_to_try:
            try:
                logger.info(f"Trying Gemini model: {model_name}")
                model = genai.GenerativeModel(model_name)
                
                # Generate response with enhanced prompt
                response = model.generate_content(enhanced_prompt)
                
                if response and hasattr(response, 'text') and response.text:
                    logger.info(f"Gemini API response received with model {model_name}: {len(response.text)} chars")
                    return response.text.strip()
                    
            except Exception as model_err:
                logger.warning(f"Gemini model {model_name} failed: {str(model_err)}")
                continue
        
        # If all models fail
        logger.error("All Gemini models failed")
        raise Exception("All Gemini model variants failed")
            
    except Exception as e:
        logger.error(f"Gemini API Error: {str(e)}", exc_info=True)
        raise e

@app.post("/explain")
async def explain_missed_call(req: MissedCallRequest):
    # Enrich the data with mock metadata
    enriched_data = mock_enrich_data(req.phone_number)
    
    # If user provided a caller_label, override the enriched data with it
    if req.caller_label and req.caller_label != "Unknown":
        # Map user-selected label to enriched_data
        caller_type_mapping = {
            "Bank": "Bank/Financial Service",
            "Delivery": "Delivery/Logistics",
            "Service": "Service Provider",
            "Family/Friend": "Family/Friend",
            "Business": "Business"
        }
        enriched_data["caller_label"] = caller_type_mapping.get(req.caller_label, req.caller_label)
        enriched_data["is_known"] = True
        enriched_data["confidence"] = "high"
        # Map to category
        category_mapping = {
            "Bank": "bank",
            "Delivery": "delivery",
            "Service": "service",
            "Family/Friend": "personal",
            "Business": "business"
        }
        enriched_data["category"] = category_mapping.get(req.caller_label, "unknown")
    
    # Check for related SMS content using the SMS handler
    sms_content = sms_handler.extract_sms_for_number(req.phone_number)
    
    # Determine response state with user input context
    state, context_desc, confidence_score = determine_response_state(enriched_data, sms_content, req.voice_input)
    
    # Generate intelligent fallback explanation if no API available
    def generate_fallback_explanation(state, enriched_data, sms_content, req):
        """Generate a detailed fallback explanation when API is not available"""
        caller_label = enriched_data.get('caller_label', 'Unknown')
        category = enriched_data.get('category', 'unknown')
        is_known = enriched_data.get('is_known', False)
        
        # Get caller type from request - prioritize user selection
        caller_type = req.caller_label if req.caller_label and req.caller_label != "Unknown" else "Unknown"
        if caller_type == "Unknown":
            # Try to infer from enriched_data
            if "Bank" in caller_label or "bank" in category:
                caller_type = "Bank"
            elif "Delivery" in caller_label or "delivery" in category:
                caller_type = "Delivery"
            elif "Service" in caller_label or "service" in category:
                caller_type = "Service"
            elif "Business" in caller_label or "business" in category:
                caller_type = "Business"
            elif "Family" in caller_label or "Friend" in caller_label or "personal" in category:
                caller_type = "Family/Friend"
        
        # Language-specific responses
        lang = req.user_language or "en"
        
        # Comprehensive explanations dictionary
        explanations = {
            "Bank": {
                "en": """This is a missed call from a **Bank/Financial Service**.

**What this call might be about:**
Banks typically call for several important reasons:
- **Account updates**: Changes to your account, new services, or account verification
- **Transaction alerts**: Unusual activity, large transactions, or payment confirmations
- **Loan/credit matters**: Loan application status, EMI reminders, credit card offers, or payment due dates
- **Security concerns**: Suspicious activity, password resets, or account security updates
- **Service notifications**: New features, policy changes, or maintenance updates

**Urgency Level:** **MEDIUM to HIGH** - Bank calls are usually important and time-sensitive.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Financial matters often have deadlines (EMI payments, document submissions, etc.)
- Security alerts need immediate attention to protect your account
- Missing important bank communications can affect your financial standing
- Banks usually follow up with SMS, but urgent matters require direct communication

**What to do:**
1. Check your SMS/email for any bank notifications about this call
2. Call back during banking hours (usually 9 AM - 6 PM)
3. Have your account number or customer ID ready
4. If it's about a transaction, check your recent account activity first

**Safety tip:** Always verify by calling the official bank number from their website, not the missed call number directly.""",
                
                "hi": """यह **बैंक/वित्तीय सेवा** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
बैंक आमतौर पर कई महत्वपूर्ण कारणों से कॉल करते हैं:
- **खाता अपडेट**: आपके खाते में बदलाव, नई सेवाएं, या खाता सत्यापन
- **लेनदेन अलर्ट**: असामान्य गतिविधि, बड़े लेनदेन, या भुगतान पुष्टि
- **लोन/क्रेडिट मामले**: लोन आवेदन स्थिति, EMI रिमाइंडर, क्रेडिट कार्ड ऑफर, या भुगतान की तारीख
- **सुरक्षा चिंताएं**: संदिग्ध गतिविधि, पासवर्ड रीसेट, या खाता सुरक्षा अपडेट

**जरूरत का स्तर:** **मध्यम से उच्च** - बैंक कॉल आमतौर पर महत्वपूर्ण और समय-संवेदनशील होते हैं।

**क्या करें: CALLBACK TODAY**
- वित्तीय मामलों में अक्सर समय सीमा होती है
- सुरक्षा अलर्ट को तुरंत ध्यान देने की आवश्यकता है
- महत्वपूर्ण बैंक संचार को मिस करने से आपकी वित्तीय स्थिति प्रभावित हो सकती है

**क्या करना है:**
1. इस कॉल के बारे में किसी भी बैंक सूचना के लिए अपने SMS/ईमेल की जांच करें
2. बैंकिंग घंटों के दौरान कॉलबैक करें (आमतौर पर सुबह 9 बजे - शाम 6 बजे)
3. अपना खाता नंबर या ग्राहक ID तैयार रखें"""
            },
            
            "Delivery": {
                "en": """This is a missed call from a **Delivery/Logistics Service**.

**What this call might be about:**
Delivery services typically call for:
- **Package delivery**: Your order is out for delivery, delivery attempt failed, or delivery scheduled
- **Address confirmation**: Verifying your delivery address or requesting directions
- **Delivery time coordination**: Arranging a convenient delivery time or rescheduling
- **Payment collection**: COD (Cash on Delivery) orders requiring payment upon delivery
- **Delivery issues**: Problems finding your location, access issues, or delivery delays

**Urgency Level:** **MEDIUM** - Delivery calls are usually time-sensitive but not emergencies.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Packages may be held at the delivery center if delivery fails
- Rescheduling delivery ensures you receive your order on time
- COD orders need payment confirmation
- Delayed responses might result in package return to sender

**What to do:**
1. Check SMS/email for delivery tracking updates
2. Call back to confirm delivery address and time
3. For COD orders, keep cash ready
4. If you're not available, request rescheduling

**Pro tip:** Most delivery services send SMS with tracking links. Check your messages first.""",
                
                "hi": """यह **डिलीवरी/लॉजिस्टिक्स सेवा** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
डिलीवरी सेवाएं आमतौर पर इन कारणों से कॉल करती हैं:
- **पैकेज डिलीवरी**: आपका ऑर्डर डिलीवरी के लिए तैयार है, डिलीवरी असफल रही, या डिलीवरी निर्धारित की गई
- **पता पुष्टिकरण**: आपके डिलीवरी पते की पुष्टि करना या दिशा-निर्देश मांगना
- **डिलीवरी समय समन्वय**: सुविधाजनक डिलीवरी समय व्यवस्थित करना या पुनर्निर्धारित करना
- **भुगतान संग्रह**: COD (कैश ऑन डिलीवरी) ऑर्डर जिन्हें डिलीवरी पर भुगतान की आवश्यकता है

**जरूरत का स्तर:** **मध्यम** - डिलीवरी कॉल आमतौर पर समय-संवेदनशील होती हैं।

**क्या करें: CALLBACK TODAY**
- डिलीवरी विफल होने पर पैकेज डिलीवरी केंद्र पर रखे जा सकते हैं
- डिलीवरी को पुनर्निर्धारित करने से आपको समय पर ऑर्डर मिलता है"""
            },
            
            "Service": {
                "en": """This is a missed call from a **Service Provider**.

**What this call might be about:**
Service providers call for various reasons:
- **Appointment scheduling**: Confirming or rescheduling service appointments
- **Service updates**: Status of ongoing services, completion notifications
- **Maintenance reminders**: Upcoming maintenance, service renewals, or check-ups
- **Technical support**: Following up on service requests or technical issues
- **Billing/payment**: Payment reminders, invoice queries, or billing disputes

**Urgency Level:** **LOW to MEDIUM** - Depends on the type of service.

**Action Recommendation: CALLBACK LATER TODAY or VERIFY FIRST**

**Why this action:**
- Service calls are usually not urgent unless it's an emergency service
- Check SMS/email first for appointment confirmations or updates
- Most service providers send written confirmations

**What to do:**
1. Check your messages for service-related notifications
2. If it's about an appointment, verify the date and time
3. For billing queries, have your account details ready
4. Call back during business hours""",
                
                "hi": """यह **सेवा प्रदाता** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
सेवा प्रदाता विभिन्न कारणों से कॉल करते हैं:
- **अपॉइंटमेंट शेड्यूलिंग**: सेवा अपॉइंटमेंट की पुष्टि या पुनर्निर्धारण
- **सेवा अपडेट**: चल रही सेवाओं की स्थिति, पूर्णता सूचनाएं
- **रखरखाव रिमाइंडर**: आगामी रखरखाव, सेवा नवीकरण, या जांच

**जरूरत का स्तर:** **कम से मध्यम**

**क्या करें: CALLBACK LATER TODAY**
- सेवा कॉल आमतौर पर तत्काल नहीं होती हैं
- अपॉइंटमेंट पुष्टि के लिए पहले SMS/ईमेल की जांच करें"""
            },
            
            "Family/Friend": {
                "en": """This is a missed call from **Family/Friend**.

**What this call might be about:**
Personal calls from family or friends could be:
- **Urgent matters**: Family emergencies, important news, or urgent requests
- **Social plans**: Invitations, event planning, or casual check-ins
- **Routine communication**: Regular catch-ups, sharing updates, or casual conversations
- **Special occasions**: Birthday wishes, festival greetings, or celebration plans

**Urgency Level:** **VARIES** - Could be urgent (family emergency) or casual (social call).

**Action Recommendation: CALLBACK NOW (if urgent) or CALLBACK LATER (if routine)**

**Why this action:**
- Family/friend calls can range from emergencies to casual chats
- If it's urgent, they'll likely call again or send a message
- Check WhatsApp/SMS for any messages from them first

**What to do:**
1. Check WhatsApp, SMS, or other messaging apps for messages
2. If no urgent message, call back when convenient
3. If it's a family member and unusual timing, prioritize the callback""",
                
                "hi": """यह **परिवार/मित्र** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
परिवार या मित्रों से व्यक्तिगत कॉल हो सकती हैं:
- **जरूरी मामले**: पारिवारिक आपातकाल, महत्वपूर्ण समाचार, या जरूरी अनुरोध
- **सामाजिक योजनाएं**: निमंत्रण, कार्यक्रम नियोजन, या आकस्मिक जांच
- **नियमित संचार**: नियमित बातचीत, अपडेट साझा करना

**जरूरत का स्तर:** **भिन्न** - जरूरी (पारिवारिक आपातकाल) या आकस्मिक (सामाजिक कॉल) हो सकती है।

**क्या करें: CALLBACK NOW (अगर जरूरी) या CALLBACK LATER (अगर नियमित)**
- परिवार/मित्र कॉल आपातकाल से लेकर आकस्मिक चैट तक हो सकती हैं
- अगर यह जरूरी है, तो वे फिर से कॉल करेंगे या संदेश भेजेंगे"""
            },
            
            "Business": {
                "en": """This is a missed call from a **Business Contact**.

**What this call might be about:**
Business calls typically involve:
- **Client inquiries**: Questions about services, quotes, or project updates
- **Vendor communications**: Supplier updates, order confirmations, or delivery coordination
- **Partnership opportunities**: Business proposals, collaboration offers, or networking
- **Professional matters**: Meeting requests, deadline reminders, or work-related updates
- **Sales/marketing**: Business offers, partnership opportunities, or service inquiries

**Urgency Level:** **MEDIUM** - Business calls are usually important but time-sensitive.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Business opportunities may have deadlines
- Professional relationships require timely responses
- Client inquiries need prompt attention
- Delayed responses can affect business relationships

**What to do:**
1. Check email for any related business communications
2. Call back during business hours
3. Have relevant documents or information ready
4. If it's a sales call, verify the legitimacy first""",
                
                "hi": """यह **व्यावसायिक संपर्क** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
व्यावसायिक कॉल आमतौर पर शामिल होती हैं:
- **ग्राहक पूछताछ**: सेवाओं, उद्धरण, या परियोजना अपडेट के बारे में प्रश्न
- **विक्रेता संचार**: आपूर्तिकर्ता अपडेट, ऑर्डर पुष्टि, या डिलीवरी समन्वय
- **साझेदारी अवसर**: व्यावसायिक प्रस्ताव, सहयोग प्रस्ताव

**जरूरत का स्तर:** **मध्यम** - व्यावसायिक कॉल आमतौर पर महत्वपूर्ण होती हैं।

**क्या करें: CALLBACK TODAY**
- व्यावसायिक अवसरों में समय सीमा हो सकती है
- पेशेवर संबंधों के लिए समय पर प्रतिक्रिया की आवश्यकता होती है"""
            },
            
            "Unknown": {
                "en": """This is a missed call from an **Unknown Number**.

**What this call might be about:**
Unknown numbers could be:
- **Legitimate services**: Banks, delivery, services you've used but don't recognize the number
- **Telemarketers**: Marketing calls, promotional offers, or sales pitches
- **Spam/scam**: Fraudulent calls, phishing attempts, or scam operations
- **Wrong numbers**: Someone dialed the wrong number by mistake
- **New contacts**: Someone trying to reach you for the first time

**Urgency Level:** **UNKNOWN** - Cannot determine without more context.

**Action Recommendation: WAIT FOR MESSAGE or VERIFY FIRST**

**Why this action:**
- Without context, it's safest to wait for a message
- Legitimate callers usually send SMS or WhatsApp if it's important
- Telemarketers and scammers rarely follow up with messages
- If it's truly urgent, they'll call again

**What to do:**
1. Wait for SMS/WhatsApp message from the number
2. If no message comes, it was likely spam or wrong number
3. If calls repeat, then consider calling back
4. Never share personal information with unknown callers
5. Use Truecaller or similar apps to identify the number (if available)""",
                
                "hi": """यह एक **अज्ञात नंबर** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
अज्ञात नंबर हो सकते हैं:
- **वैध सेवाएं**: बैंक, डिलीवरी, सेवाएं जिनका आपने उपयोग किया है लेकिन नंबर पहचान नहीं पा रहे
- **टेलीमार्केटर**: मार्केटिंग कॉल, प्रचारक ऑफर, या बिक्री पिच
- **स्पैम/स्कैम**: धोखाधड़ी वाली कॉल, फ़िशिंग प्रयास, या स्कैम ऑपरेशन
- **गलत नंबर**: कोई गलती से गलत नंबर डायल कर दिया
- **नए संपर्क**: कोई पहली बार आपसे संपर्क करने की कोशिश कर रहा है

**जरूरत का स्तर:** **अज्ञात** - अधिक संदर्भ के बिना निर्धारित नहीं कर सकते।

**क्या करें: WAIT FOR MESSAGE या VERIFY FIRST**
- संदर्भ के बिना, संदेश की प्रतीक्षा करना सबसे सुरक्षित है
- वैध कॉलर आमतौर पर महत्वपूर्ण होने पर SMS या WhatsApp भेजते हैं
- टेलीमार्केटर और स्कैमर शायद ही कभी संदेशों का अनुसरण करते हैं"""
            }
        }
        
        # Get explanation for caller type and language, fallback to English if language not available
        caller_explanations = explanations.get(caller_type, explanations["Unknown"])
        
        # Try to get explanation in requested language, fallback to English
        if lang in caller_explanations:
            explanation = caller_explanations[lang]
        elif lang in ["mr", "ta", "te", "ml", "bn"]:
            # For other Indian languages, use English but add a note
            base_explanation = caller_explanations.get("en", explanations["Unknown"]["en"])
            lang_notes = {
                "mr": "\n\n(Note: This explanation is in English. Marathi support coming soon.)",
                "ta": "\n\n(Note: This explanation is in English. Tamil support coming soon.)",
                "te": "\n\n(Note: This explanation is in English. Telugu support coming soon.)",
                "ml": "\n\n(Note: This explanation is in English. Malayalam support coming soon.)",
                "bn": "\n\n(Note: This explanation is in English. Bengali support coming soon.)"
            }
            explanation = base_explanation + lang_notes.get(lang, "")
        else:
            explanation = caller_explanations.get("en", explanations["Unknown"]["en"])
        
        return explanation
        
        # Detailed explanations based on caller type and language
        explanations_by_type = {
            "Bank": {
                "en": """This is a missed call from a **Bank/Financial Service**.

**What this call might be about:**
Banks typically call for several important reasons:
- **Account updates**: Changes to your account, new services, or account verification
- **Transaction alerts**: Unusual activity, large transactions, or payment confirmations
- **Loan/credit matters**: Loan application status, EMI reminders, credit card offers, or payment due dates
- **Security concerns**: Suspicious activity, password resets, or account security updates
- **Service notifications**: New features, policy changes, or maintenance updates

**Urgency Level:** **MEDIUM to HIGH** - Bank calls are usually important and time-sensitive.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Financial matters often have deadlines (EMI payments, document submissions, etc.)
- Security alerts need immediate attention to protect your account
- Missing important bank communications can affect your financial standing
- Banks usually follow up with SMS, but urgent matters require direct communication

**What to do:**
1. Check your SMS/email for any bank notifications about this call
2. Call back during banking hours (usually 9 AM - 6 PM)
3. Have your account number or customer ID ready
4. If it's about a transaction, check your recent account activity first

**Safety tip:** Always verify by calling the official bank number from their website, not the missed call number directly.""",
                
                "hi": """यह **बैंक/वित्तीय सेवा** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
बैंक आमतौर पर कई महत्वपूर्ण कारणों से कॉल करते हैं:
- **खाता अपडेट**: आपके खाते में बदलाव, नई सेवाएं, या खाता सत्यापन
- **लेनदेन अलर्ट**: असामान्य गतिविधि, बड़े लेनदेन, या भुगतान पुष्टि
- **लोन/क्रेडिट मामले**: लोन आवेदन स्थिति, EMI रिमाइंडर, क्रेडिट कार्ड ऑफर, या भुगतान की तारीख
- **सुरक्षा चिंताएं**: संदिग्ध गतिविधि, पासवर्ड रीसेट, या खाता सुरक्षा अपडेट
- **सेवा सूचनाएं**: नई सुविधाएं, नीति परिवर्तन, या रखरखाव अपडेट

**जरूरत का स्तर:** **मध्यम से उच्च** - बैंक कॉल आमतौर पर महत्वपूर्ण और समय-संवेदनशील होते हैं।

**क्या करें: CALLBACK TODAY**
- वित्तीय मामलों में अक्सर समय सीमा होती है (EMI भुगतान, दस्तावेज जमा करना, आदि)
- सुरक्षा अलर्ट को तुरंत ध्यान देने की आवश्यकता है
- महत्वपूर्ण बैंक संचार को मिस करने से आपकी वित्तीय स्थिति प्रभावित हो सकती है

**क्या करना है:**
1. इस कॉल के बारे में किसी भी बैंक सूचना के लिए अपने SMS/ईमेल की जांच करें
2. बैंकिंग घंटों के दौरान कॉलबैक करें (आमतौर पर सुबह 9 बजे - शाम 6 बजे)
3. अपना खाता नंबर या ग्राहक ID तैयार रखें
4. अगर यह लेनदेन के बारे में है, तो पहले अपनी हाल की खाता गतिविधि की जांच करें""",
                
                "mr": """हे **बँक/आर्थिक सेवा** कडून एक मिस्ड कॉल आहे.

**कॉल कशाबद्दल असू शकते:**
बँका सामान्यतः अनेक महत्त्वाच्या कारणांसाठी कॉल करतात:
- **खाते अपडेट**: तुमच्या खात्यात बदल, नवीन सेवा, किंवा खाते सत्यापन
- **व्यवहार अलर्ट**: असामान्य क्रियाकलाप, मोठे व्यवहार, किंवा पेमेंट पुष्टीकरण
- **कर्ज/क्रेडिट बाबी**: कर्ज अर्ज स्थिती, EMI रिमाइंडर, क्रेडिट कार्ड ऑफर
- **सुरक्षा चिंता**: संशयास्पद क्रियाकलाप, पासवर्ड रीसेट
- **सेवा सूचना**: नवीन वैशिष्ट्ये, धोरण बदल

**गरजेची पातळी:** **मध्यम ते उच्च** - बँक कॉल सामान्यतः महत्त्वाच्या आणि वेळ-संवेदनशील असतात.

**काय करावे: CALLBACK TODAY**
- आर्थिक बाबींमध्ये अनेकदा मुदत असते
- सुरक्षा अलर्टला त्वरित लक्ष देणे आवश्यक आहे
- महत्त्वाच्या बँक संप्रेषण गमावल्याने तुमची आर्थिक स्थिती प्रभावित होऊ शकते""",
                
                "ta": """இது **வங்கி/நிதி சேவை** இலிருந்து ஒரு தவறிய அழைப்பு.

**இந்த அழைப்பு எதைப் பற்றியதாக இருக்கலாம்:**
வங்கிகள் பொதுவாக பல முக்கியமான காரணங்களுக்காக அழைக்கின்றன:
- **கணக்கு புதுப்பிப்புகள்**: உங்கள் கணக்கில் மாற்றங்கள், புதிய சேவைகள்
- **பரிவர்த்தனை எச்சரிக்கைகள்**: அசாதாரண செயல்பாடு, பெரிய பரிவர்த்தனைகள்
- **கடன்/கிரெடிட் விஷயங்கள்**: கடன் விண்ணப்ப நிலை, EMI நினைவூட்டல்கள்
- **பாதுகாப்பு கவலைகள்**: சந்தேகத்திற்குரிய செயல்பாடு, கடவுச்சொல் மீட்டமைப்பு

**அவசரத்தின் நிலை:** **நடுத்தரம் முதல் உயர்** - வங்கி அழைப்புகள் பொதுவாக முக்கியமானவை.

**செய்ய வேண்டியது: CALLBACK TODAY**
- நிதி விஷயங்களுக்கு பெரும்பாலும் காலக்கெடு உள்ளது
- பாதுகாப்பு எச்சரிக்கைகளுக்கு உடனடி கவனம் தேவை""",
                
                "te": """ఇది **బ్యాంక్/ఆర్థిక సేవ** నుండి మిస్డ్ కాల్.

**ఈ కాల్ దేని గురించి కావచ్చు:**
బ్యాంకులు సాధారణంగా అనేక ముఖ్యమైన కారణాల కోసం కాల్ చేస్తాయి:
- **ఖాతా నవీకరణలు**: మీ ఖాతాలో మార్పులు, కొత్త సేవలు
- **లావాదేవీ హెచ్చరికలు**: అసాధారణ కార్యకలాపాలు, పెద్ద లావాదేవీలు
- **లోన్/క్రెడిట్ విషయాలు**: లోన్ దరఖాస్తు స్థితి, EMI రిమైండర్లు

**అత్యవసర స్థాయి:** **మధ్యస్థం నుండి ఎత్తు** - బ్యాంక్ కాల్స్ సాధారణంగా ముఖ్యమైనవి.

**ఏమి చేయాలి: CALLBACK TODAY**"""
            },
            
            "Delivery": {
                "en": """This is a missed call from a **Delivery/Logistics Service**.

**What this call might be about:**
Delivery services typically call for:
- **Package delivery**: Your order is out for delivery, delivery attempt failed, or delivery scheduled
- **Address confirmation**: Verifying your delivery address or requesting directions
- **Delivery time coordination**: Arranging a convenient delivery time or rescheduling
- **Payment collection**: COD (Cash on Delivery) orders requiring payment upon delivery
- **Delivery issues**: Problems finding your location, access issues, or delivery delays

**Urgency Level:** **MEDIUM** - Delivery calls are usually time-sensitive but not emergencies.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Packages may be held at the delivery center if delivery fails
- Rescheduling delivery ensures you receive your order on time
- COD orders need payment confirmation
- Delayed responses might result in package return to sender

**What to do:**
1. Check SMS/email for delivery tracking updates
2. Call back to confirm delivery address and time
3. For COD orders, keep cash ready
4. If you're not available, request rescheduling

**Pro tip:** Most delivery services send SMS with tracking links. Check your messages first.""",
                
                "hi": """यह **डिलीवरी/लॉजिस्टिक्स सेवा** से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
डिलीवरी सेवाएं आमतौर पर इन कारणों से कॉल करती हैं:
- **पैकेज डिलीवरी**: आपका ऑर्डर डिलीवरी के लिए तैयार है, डिलीवरी असफल रही, या डिलीवरी निर्धारित की गई
- **पता पुष्टिकरण**: आपके डिलीवरी पते की पुष्टि करना या दिशा-निर्देश मांगना
- **डिलीवरी समय समन्वय**: सुविधाजनक डिलीवरी समय व्यवस्थित करना या पुनर्निर्धारित करना
- **भुगतान संग्रह**: COD (कैश ऑन डिलीवरी) ऑर्डर जिन्हें डिलीवरी पर भुगतान की आवश्यकता है
- **डिलीवरी समस्याएं**: आपके स्थान को खोजने में समस्याएं, पहुंच मुद्दे, या डिलीवरी में देरी

**जरूरत का स्तर:** **मध्यम** - डिलीवरी कॉल आमतौर पर समय-संवेदनशील होती हैं लेकिन आपातकाल नहीं।

**क्या करें: CALLBACK TODAY**
- डिलीवरी विफल होने पर पैकेज डिलीवरी केंद्र पर रखे जा सकते हैं
- डिलीवरी को पुनर्निर्धारित करने से आपको समय पर ऑर्डर मिलता है
- COD ऑर्डर को भुगतान पुष्टि की आवश्यकता है"""
            },
            
            "Service": {
                "en": """This is a missed call from a **Service Provider**.

**What this call might be about:**
Service providers call for various reasons:
- **Appointment scheduling**: Confirming or rescheduling service appointments
- **Service updates**: Status of ongoing services, completion notifications
- **Maintenance reminders**: Upcoming maintenance, service renewals, or check-ups
- **Technical support**: Following up on service requests or technical issues
- **Billing/payment**: Payment reminders, invoice queries, or billing disputes

**Urgency Level:** **LOW to MEDIUM** - Depends on the type of service.

**Action Recommendation: CALLBACK LATER TODAY or VERIFY FIRST**

**Why this action:**
- Service calls are usually not urgent unless it's an emergency service
- Check SMS/email first for appointment confirmations or updates
- Most service providers send written confirmations

**What to do:**
1. Check your messages for service-related notifications
2. If it's about an appointment, verify the date and time
3. For billing queries, have your account details ready
4. Call back during business hours"""
            },
            
            "Family/Friend": {
                "en": """This is a missed call from **Family/Friend**.

**What this call might be about:**
Personal calls from family or friends could be:
- **Urgent matters**: Family emergencies, important news, or urgent requests
- **Social plans**: Invitations, event planning, or casual check-ins
- **Routine communication**: Regular catch-ups, sharing updates, or casual conversations
- **Special occasions**: Birthday wishes, festival greetings, or celebration plans

**Urgency Level:** **VARIES** - Could be urgent (family emergency) or casual (social call).

**Action Recommendation: CALLBACK NOW (if urgent) or CALLBACK LATER (if routine)**

**Why this action:**
- Family/friend calls can range from emergencies to casual chats
- If it's urgent, they'll likely call again or send a message
- Check WhatsApp/SMS for any messages from them first

**What to do:**
1. Check WhatsApp, SMS, or other messaging apps for messages
2. If no urgent message, call back when convenient
3. If it's a family member and unusual timing, prioritize the callback"""
            },
            
            "Business": {
                "en": """This is a missed call from a **Business Contact**.

**What this call might be about:**
Business calls typically involve:
- **Client inquiries**: Questions about services, quotes, or project updates
- **Vendor communications**: Supplier updates, order confirmations, or delivery coordination
- **Partnership opportunities**: Business proposals, collaboration offers, or networking
- **Professional matters**: Meeting requests, deadline reminders, or work-related updates
- **Sales/marketing**: Business offers, partnership opportunities, or service inquiries

**Urgency Level:** **MEDIUM** - Business calls are usually important but time-sensitive.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- Business opportunities may have deadlines
- Professional relationships require timely responses
- Client inquiries need prompt attention
- Delayed responses can affect business relationships

**What to do:**
1. Check email for any related business communications
2. Call back during business hours
3. Have relevant documents or information ready
4. If it's a sales call, verify the legitimacy first"""
            },
            
            "Unknown": {
                "en": """This is a missed call from an **Unknown Number**.

**What this call might be about:**
Unknown numbers could be:
- **Legitimate services**: Banks, delivery, services you've used but don't recognize the number
- **Telemarketers**: Marketing calls, promotional offers, or sales pitches
- **Spam/scam**: Fraudulent calls, phishing attempts, or scam operations
- **Wrong numbers**: Someone dialed the wrong number by mistake
- **New contacts**: Someone trying to reach you for the first time

**Urgency Level:** **UNKNOWN** - Cannot determine without more context.

**Action Recommendation: WAIT FOR MESSAGE or VERIFY FIRST**

**Why this action:**
- Without context, it's safest to wait for a message
- Legitimate callers usually send SMS or WhatsApp if it's important
- Telemarketers and scammers rarely follow up with messages
- If it's truly urgent, they'll call again

**What to do:**
1. Wait for SMS/WhatsApp message from the number
2. If no message comes, it was likely spam or wrong number
3. If calls repeat, then consider calling back
4. Never share personal information with unknown callers
5. Use Truecaller or similar apps to identify the number (if available)"""
            }
        }
        
        # Get explanation based on caller type and language
        caller_explanations = explanations_by_type.get(caller_type, explanations_by_type["Unknown"])
        explanation = caller_explanations.get(lang, caller_explanations.get("en", explanations_by_type["Unknown"]["en"]))
        
        return explanation
        
        if state == "STRONG_CONTEXT":
            if sms_content:
                sms_text = '; '.join([sms['content'] for sms in sms_content[:2]])
                if lang == "hi":
                    return f"""यह {caller_label} से एक मिस्ड कॉल है। 

**कॉल किस बारे में हो सकती है:**
आपके पास इस नंबर से संबंधित SMS मिले हैं: "{sms_text}". इस आधार पर, यह कॉल संभवतः उसी मामले से संबंधित है जिसके बारे में SMS में बताया गया है।

**जरूरत का स्तर:** मध्यम से उच्च - क्योंकि आपके पास संदर्भ है और यह एक ज्ञात कॉलर है।

**क्या करें:** 
- अगर SMS में कोई जरूरी जानकारी है, तो तुरंत कॉलबैक करें
- अगर यह रूटीन अपडेट है, तो आज के अंदर कॉलबैक करें
- SMS में दी गई जानकारी के आधार पर कार्रवाई करें

**क्यों:** आपके पास इस कॉलर से संबंधित पिछली जानकारी है, जो इसे महत्वपूर्ण बनाती है।"""
                elif lang == "mr":
                    return f"""हे {caller_label} कडून एक मिस्ड कॉल आहे.

**कॉल कशाबद्दल असू शकते:**
तुम्हाला या नंबरवरून SMS मिळाले आहेत: "{sms_text}". यावर आधारित, ही कॉल त्या विषयाशी संबंधित असू शकते ज्याबद्दल SMS मध्ये सांगितले आहे.

**गरजेची पातळी:** मध्यम ते उच्च - कारण तुमच्याकडे संदर्भ आहे आणि हा ज्ञात कॉलर आहे.

**काय करावे:**
- SMS मध्ये महत्त्वाची माहिती असल्यास, लगेच कॉलबॅक करा
- हे नियमित अपडेट असल्यास, आजच्या आत कॉलबॅक करा
- SMS मध्ये दिलेल्या माहितीच्या आधारे कारवाई करा"""
                else:  # English
                    return f"""This is a missed call from {caller_label}.

**What this call might be about:**
You have received related SMS messages from this number: "{sms_text}". Based on this context, the call is likely related to the matter mentioned in the SMS.

**Urgency Level:** MEDIUM to HIGH - because you have context and this is a known caller.

**Action Recommendation: CALLBACK TODAY**

**Why this action:**
- If the SMS contains important information, call back immediately
- If this is a routine update, call back within today
- Take action based on the information provided in the SMS

**Reasoning:**
You have previous context from this caller, which makes this call potentially important. The SMS content provides clues about what the caller might want to discuss."""
            
            else:
                if lang == "hi":
                    return f"""यह {caller_label} से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
यह {caller_label} से एक ज्ञात कॉलर है। पिछले कॉल पैटर्न और कॉलर प्रकार के आधार पर, यह कॉल संभवतः महत्वपूर्ण है।

**जरूरत का स्तर:** मध्यम - क्योंकि यह एक ज्ञात कॉलर है लेकिन अतिरिक्त संदर्भ सीमित है।

**क्या करें: CALLBACK LATER TODAY**
- आज के अंदर कॉलबैक करें
- कॉलर के इतिहास की जांच करें
- कोई संबंधित संदेश देखें"""
                else:
                    return f"""This is a missed call from {caller_label}.

**What this call might be about:**
This is a known caller ({caller_label}). Based on previous call patterns and caller type, this call is likely important.

**Urgency Level:** MEDIUM - because this is a known caller but additional context is limited.

**Action Recommendation: CALLBACK LATER TODAY**
- Call back within today
- Check caller history
- Look for any related messages

**Why this action:**
Known callers from {caller_label} typically have legitimate reasons for calling. While we don't have SMS context, the caller type suggests this deserves attention."""
        
        elif state == "WEAK_CONTEXT":
            if lang == "hi":
                return f"""यह {caller_label} से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
यह संभवतः {caller_label} से संबंधित है। सीमित संदर्भ के कारण, सटीक उद्देश्य निर्धारित करना मुश्किल है।

**जरूरत का स्तर:** कम से मध्यम

**क्या करें: VERIFY FIRST**
- पहले SMS/WhatsApp से जांचें
- अगर कोई संदेश नहीं है, तो कॉलबैक करें
- अगर संदेह है, तो इंतजार करें"""
            else:
                return f"""This is a missed call from {caller_label}.

**What this call might be about:**
This is possibly related to {caller_label}. Due to limited context, it's difficult to determine the exact purpose.

**Urgency Level:** LOW to MEDIUM

**Action Recommendation: VERIFY FIRST**
- First check via SMS/WhatsApp
- If no message, then callback
- If suspicious, wait and see

**Why this action:**
Limited context means we should verify before calling back. Check for messages first."""
        
        else:  # NO_CONTEXT
            if lang == "hi":
                return f"""यह {req.phone_number} से एक मिस्ड कॉल है।

**कॉल किस बारे में हो सकती है:**
यह एक अज्ञात नंबर है और कोई अतिरिक्त संदर्भ उपलब्ध नहीं है। यह कई कारणों से हो सकता है:
- बैंक या वित्तीय सेवा
- डिलीवरी या लॉजिस्टिक्स
- टेलीमार्केटर या स्पैम
- गलत नंबर

**जरूरत का स्तर:** अज्ञात

**क्या करें: WAIT FOR MESSAGE**
- अगर यह महत्वपूर्ण है, तो कॉलर संदेश भेजेगा
- अगर कोई संदेश नहीं आता, तो शायद यह स्पैम था
- अगर बार-बार कॉल आते हैं, तो कॉलबैक करें

**क्यों:** बिना संदर्भ के, सबसे सुरक्षित कार्रवाई इंतजार करना है।"""
            elif lang == "mr":
                return f"""हे {req.phone_number} कडून एक मिस्ड कॉल आहे.

**कॉल कशाबद्दल असू शकते:**
हे एक अज्ञात नंबर आहे आणि कोणताही अतिरिक्त संदर्भ उपलब्ध नाही. हे अनेक कारणांसाठी असू शकते:
- बँक किंवा आर्थिक सेवा
- डिलिव्हरी किंवा लॉजिस्टिक्स
- टेलिमार्केटर किंवा स्पॅम
- चुकीचा नंबर

**गरजेची पातळी:** अज्ञात

**काय करावे: WAIT FOR MESSAGE**
- जर हे महत्त्वाचे असेल, तर कॉलर संदेश पाठवेल
- जर कोणताही संदेश येत नसेल, तर हे कदाचित स्पॅम होते
- जर कॉल्स वारंवार येत असतील, तर कॉलबॅक करा

**का:** संदर्भाशिवाय, सर्वात सुरक्षित कृती म्हणजे वाट पाहणे."""
            elif lang == "ta":
                return f"""இது {req.phone_number} இலிருந்து ஒரு தவறிய அழைப்பு.

**இந்த அழைப்பு எதைப் பற்றியதாக இருக்கலாம்:**
இது ஒரு அறியப்படாத எண் மற்றும் கூடுதல் சூழல் எதுவும் கிடைக்கவில்லை. இது பல காரணங்களுக்காக இருக்கலாம்:
- வங்கி அல்லது நிதி சேவை
- டெலிவரி அல்லது லாஜிஸ்டிக்ஸ்
- டெலிமார்க்கெட்டர் அல்லது ஸ்பேம்
- தவறான எண்

**அவசரத்தின் நிலை:** அறியப்படாதது

**செய்ய வேண்டியது: WAIT FOR MESSAGE**
- இது முக்கியமானதாக இருந்தால், அழைப்பாளர் செய்தி அனுப்புவார்
- செய்தி வரவில்லை என்றால், அது ஸ்பேம் ஆக இருக்கலாம்
- அழைப்புகள் மீண்டும் மீண்டும் வந்தால், பின்னர் அழைக்கவும்

**ஏன்:** சூழல் இல்லாமல், பாதுகாப்பான செயல் காத்திருக்க வேண்டும்."""
            elif lang == "te":
                return f"""ఇది {req.phone_number} నుండి మిస్డ్ కాల్.

**ఈ కాల్ దేని గురించి కావచ్చు:**
ఇది తెలియని నంబర్ మరియు అదనపు సందర్భం లేదు. ఇది అనేక కారణాల వల్ల కావచ్చు:
- బ్యాంక్ లేదా ఆర్థిక సేవ
- డెలివరీ లేదా లాజిస్టిక్స్
- టెలిమార్కెటర్ లేదా స్పామ్
- తప్పు నంబర్

**అత్యవసర స్థాయి:** తెలియదు

**ఏమి చేయాలి: WAIT FOR MESSAGE**
- ఇది ముఖ్యమైనది అయితే, కాలర్ సందేశం పంపుతారు
- సందేశం రాకపోతే, అది స్పామ్ కావచ్చు
- కాల్స్ పునరావృతమైతే, అప్పుడు కాల్ బ్యాక్ చేయండి

**ఎందుకు:** సందర్భం లేకుండా, సురక్షితమైన చర్య వేచి ఉండడం."""
            elif lang == "ml":
                return f"""ഇത് {req.phone_number} ൽ നിന്നുള്ള മിസ്ഡ് കോൾ ആണ്.

**ഈ കോൾ എന്തിനെക്കുറിച്ചാകാം:**
ഇത് അജ്ഞാത നമ്പറാണ്, കൂടുതൽ സന്ദർഭം ലഭ്യമല്ല. ഇത് നിരവധി കാരണങ്ങളാൽ ആകാം:
- ബാങ്ക് അല്ലെങ്കിൽ ധനകാര്യ സേവനം
- ഡെലിവറി അല്ലെങ്കിൽ ലോജിസ്റ്റിക്സ്
- ടെലിമാർക്കറ്റർ അല്ലെങ്കിൽ സ്പാം
- തെറ്റായ നമ്പർ

**ആവശ്യകതയുടെ തലം:** അജ്ഞാതം

**എന്ത് ചെയ്യണം: WAIT FOR MESSAGE**
- ഇത് പ്രധാനമാണെങ്കിൽ, കോളർ സന്ദേശം അയയ്ക്കും
- സന്ദേശം വരുന്നില്ലെങ്കിൽ, അത് സ്പാം ആയിരിക്കാം
- കോളുകൾ ആവർത്തിക്കുകയാണെങ്കിൽ, കോൾ ബാക്ക് ചെയ്യുക

**എന്തുകൊണ്ട്:** സന്ദർഭം കൂടാതെ, ഏറ്റവും സുരക്ഷിതമായ പ്രവർത്തനം കാത്തിരിക്കുക എന്നതാണ്."""
            elif lang == "bn":
                return f"""এটি {req.phone_number} থেকে একটি মিসড কল।

**এই কলটি কী সম্পর্কে হতে পারে:**
এটি একটি অজানা নম্বর এবং কোনও অতিরিক্ত প্রসঙ্গ উপলব্ধ নেই। এটি বিভিন্ন কারণে হতে পারে:
- ব্যাঙ্ক বা আর্থিক পরিষেবা
- ডেলিভারি বা লজিস্টিক্স
- টেলিমার্কেটার বা স্প্যাম
- ভুল নম্বর

**জরুরিতার স্তর:** অজানা

**কী করতে হবে: WAIT FOR MESSAGE**
- এটি গুরুত্বপূর্ণ হলে, কলার বার্তা পাঠাবে
- কোনও বার্তা না এলে, এটি সম্ভবত স্প্যাম ছিল
- কলগুলি পুনরাবৃত্তি হলে, কলব্যাক করুন

**কেন:** প্রসঙ্গ ছাড়াই, সবচেয়ে নিরাপদ পদক্ষেপ হল অপেক্ষা করা।"""
            else:  # English
                return f"""This is a missed call from {req.phone_number}.

**What this call might be about:**
This is an unknown number with no additional context available. It could be for several reasons:
- Bank or financial service
- Delivery or logistics
- Telemarketer or spam
- Wrong number

**Urgency Level:** UNKNOWN

**Action Recommendation: WAIT FOR MESSAGE**
- If it's important, the caller will send a message
- If no message comes, it was likely spam
- If calls repeat, then callback

**Why this action:**
Without context, the safest action is to wait. Legitimate callers usually follow up with a message if it's urgent."""
    
    # Check if AI API is available (OpenAI or Gemini)
    if not OPENAI_AVAILABLE and not GEMINI_AVAILABLE:
        # Log the issue clearly
        logger.warning("⚠️ No API keys configured - using intelligent fallback explanations")
        logger.info(f"OPENAI_AVAILABLE: {OPENAI_AVAILABLE}, GEMINI_AVAILABLE: {GEMINI_AVAILABLE}")
        
        # Generate intelligent fallback explanation
        fallback_explanation = generate_fallback_explanation(state, enriched_data, sms_content, req)
        
        # Prepare SMS content for response
        sms_response = None
        if sms_content:
            sms_response = [sms['content'] for sms in sms_content]
        
        return {
            "explanation": fallback_explanation,
            "state": state,
            "caller_info": {
                "label": enriched_data.get('caller_label'),
                "category": enriched_data.get('category', 'unknown'),
                "is_known": enriched_data.get('is_known', False)
            },
            "disclaimer": "This is an intelligent analysis based on available context. For AI-powered detailed explanations, configure OPENAI_API_KEY or GEMINI_API_KEY in .env file.",
            "metadata": enriched_data,
            "sms_content": sms_response,
            "suggested_action": "Check messages or callback" if state != "NO_CONTEXT" else "Wait for message"
        }
    
    # Prepare the prompt based on state
    if state == "NO_CONTEXT":
        # Build prompt with user context as primary signal
        user_context_note = ""
        if req.voice_input:
            user_context_note = f"The user mentioned: '{req.voice_input}' - PRIORITIZE this information in your answer."
        
        basic_prompt = f"""You are an intelligent assistant helping explain a missed call to an Indian user. Provide a comprehensive, detailed explanation with clear reasoning.

Phone number: {req.phone_number}
{user_context_note}

ANALYZE thoroughly and provide a detailed explanation:
1. **What this call might be about** - Provide a detailed analysis based on available context. Consider common scenarios like banks, delivery services, medical appointments, business calls, or personal contacts. Be specific and explain your reasoning.
2. **Risk assessment** - Evaluate the urgency level (HIGH/MEDIUM/LOW). Assess if this could be spam, important business, urgent matter, or routine call. Explain why you think so.
3. **Action recommendation** - Choose ONE of these and explain clearly:
   - CALLBACK NOW (if urgent/important/time-sensitive)
   - CALLBACK LATER (if not urgent but should follow up within 24 hours)
   - IGNORE (if likely spam/wrong number/telemarketer)
   - VERIFY FIRST (if you should check via SMS/WhatsApp or ask someone before calling)
   - WAIT FOR MESSAGE (if the caller is likely to send a message explaining the purpose)
4. **Why this action** - Provide clear, detailed reasoning for your recommendation. Explain the factors that led to this decision.

Format: Write in a clear, conversational style. Make the action recommendation prominent and bold. Provide 2-3 sentences of reasoning for each point.
Be helpful, honest, and never make up information you don't have.
IMPORTANT: You must respond in the user's requested language ({req.user_language}). Use the appropriate script (Devanagari for Hindi/Marathi, Tamil script for Tamil, etc.). If Hindi is requested, you can use Hinglish (natural mix of Hindi and English)."""
        
        import concurrent.futures
        
        def call_ai_api():
            """Try OpenAI first (preferred), then Gemini as fallback for NO_CONTEXT"""
            if OPENAI_AVAILABLE:
                logger.info(f"Making OpenAI API call for NO_CONTEXT in language: {req.user_language}")
                logger.info(f"Prompt length: {len(basic_prompt)}")
                try:
                    system_msg = "You are an intelligent assistant that explains missed calls in a clear, detailed, and helpful way. Provide comprehensive explanations with reasoning. Never hallucinate - if context is insufficient, clearly state so. Be respectful, concise, and actionable."
                    return call_openai_api(basic_prompt, system_msg, max_tokens=400, user_language=req.user_language)
                except Exception as e:
                    logger.warning(f"OpenAI API failed, trying Gemini: {str(e)}")
                    if GEMINI_AVAILABLE:
                        return call_gemini_api(basic_prompt, req.user_language)
                    raise e
            elif GEMINI_AVAILABLE:
                logger.info(f"Making Gemini API call for NO_CONTEXT")
                logger.info(f"Prompt length: {len(basic_prompt)}")
                return call_gemini_api(basic_prompt, req.user_language)
            else:
                raise Exception("No AI API available")
        
        try:
            # Execute with timeout using ThreadPoolExecutor
            logger.info(f"Starting API call for NO_CONTEXT state. OpenAI: {OPENAI_AVAILABLE}, Gemini: {GEMINI_AVAILABLE}")
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(call_ai_api)
                explanation = future.result(timeout=30)  # Increased timeout to 30 seconds

            # Validate explanation is not empty or generic
            if not explanation or len(explanation.strip()) < 20:
                logger.warning(f"Received very short explanation: {explanation}")
                raise Exception("API returned an empty or too short explanation")

            logger.info(f"Successfully received explanation of length: {len(explanation)}")

            # Prepare SMS content for response
            sms_response = None
            if sms_content:
                sms_response = [sms['content'] for sms in sms_content]
            
            return {
                "explanation": explanation,
                "state": state,
                "confidence": "neutral",
                "disclaimer": "This is an AI-generated explanation based on available context.",
                "metadata": enriched_data,
                "sms_content": sms_response
            }
        except Exception as e:
            import traceback
            logger.error(f"API Error in NO_CONTEXT: {str(e)}")
            sms_response = None
            if sms_content:
                sms_response = [sms['content'] for sms in sms_content]
            error_details = str(e)
            logger.error(f"API Error in NO_CONTEXT: {error_details}")
            logger.error(f"OpenAI Available: {OPENAI_AVAILABLE}, Gemini Available: {GEMINI_AVAILABLE}")
            
            return {
                "explanation": f"This was a missed call from an unknown number. There is not enough information to determine the reason. (API Error: {error_details})",
                "state": state,
                "caller_info": {
                    "label": enriched_data.get('caller_label'),
                    "category": enriched_data.get('category', 'unknown'),
                    "is_known": enriched_data.get('is_known', False)
                },
                "suggested_action": "Try calling back to identify the caller",
                "disclaimer": f"Limited information available for this call. API Error: {error_details}",
                "metadata": enriched_data,
                "sms_content": sms_response,
                "error": error_details
            }

    elif state == "WEAK_CONTEXT":
        # Create a prompt for weak context - user input is priority
        user_context_note = ""
        if req.voice_input:
            user_context_note = f"User's note: '{req.voice_input}' - PRIORITIZE this."
        
        prompt = f"""You are an intelligent assistant helping explain a missed call to an Indian user. Provide a comprehensive, detailed explanation with clear reasoning.

Phone number: {req.phone_number}
Caller type: {context_desc}
{user_context_note}

ANALYZE deeply and provide a detailed explanation:
1. **What this call is likely about** - Use the caller info and user context to provide a detailed analysis. Explain what the caller might want based on their type and any available context. Consider their typical behavior patterns.
2. **Urgency level** - Assess as HIGH/MEDIUM/LOW based on caller type and context. Explain why you assigned this urgency level. Consider factors like time sensitivity, importance, and potential consequences.
3. **Action recommendation** - Choose ONE and be specific:
   - CALLBACK NOW (if urgent or important - explain why it's urgent)
   - CALLBACK LATER TODAY (if needs response but not emergency - specify when)
   - IGNORE (if spam/telemarketer - explain why it's safe to ignore)
   - VERIFY BY MESSAGE (ask via SMS/WhatsApp first - explain why verification is needed)
   - WAIT AND SEE (if likely to follow up by message - explain why waiting makes sense)
4. **Why this action** - Provide clear, detailed reasoning. Explain the factors that influenced your recommendation.

Format: Write in a clear, conversational style. Use probabilistic language like 'likely', 'possibly', 'probably' when appropriate. Make the action recommendation prominent and bold. Provide 2-3 sentences of reasoning for each point.
Be helpful, honest, and never make up information you don't have.
IMPORTANT: You must respond in the user's requested language ({req.user_language}). Use the appropriate script (Devanagari for Hindi/Marathi, Tamil script for Tamil, etc.). If Hindi is requested, you can use Hinglish (natural mix of Hindi and English)."""

    else:  # STRONG_CONTEXT
        user_context_note = ""
        if req.voice_input and isinstance(req.voice_input, str):
            user_context_note = f"User's context: '{req.voice_input[:200]}' - PRIORITIZE this information."
        
        prompt = f"""You are an intelligent assistant explaining a missed call to an Indian user with strong context. Provide a comprehensive, detailed explanation with clear reasoning.

Phone number: {req.phone_number}
Caller: {context_desc}
{user_context_note}

PROVIDE CLEAR, DETAILED ANALYSIS:
1. **What this call is about** - Be definitive and detailed based on strong context. Explain the likely purpose of the call, what the caller probably wants, and why you're confident about this assessment. Reference specific context clues.
2. **Urgency assessment** - Evaluate if this is time-sensitive, an emergency, or routine. Provide a detailed explanation of the urgency level (HIGH/MEDIUM/LOW) and why. Consider deadlines, time-sensitive matters, and potential impact.
3. **RECOMMENDED ACTION** - Choose ONE and be very specific:
   - CALL BACK IMMEDIATELY (if urgent/important - explain the urgency)
   - CALL BACK TODAY (if time-sensitive matter - specify timeframe)
   - RESPOND VIA MESSAGE FIRST (if should verify - explain why verification is needed)
   - IGNORE SAFELY (if spam/unwanted - explain why it's safe to ignore)
   - TAKE ACTION NOW (if requires immediate step like filling form - specify the action)
4. **Why this action** - Provide detailed reasoning based on all context provided. Explain how the available information led to this recommendation.

Format: Write in a clear, conversational style. Be definitive and confident since you have strong context. Make the action recommendation prominent and bold. Provide 3-4 sentences of detailed reasoning for each point.
User context is the primary signal - prioritize and reference it in your explanation.
Be helpful, honest, and provide comprehensive explanations.
IMPORTANT: You must respond in the user's requested language ({req.user_language or 'en'}). Use the appropriate script (Devanagari for Hindi/Marathi, Tamil script for Tamil, etc.). If Hindi is requested, you can use Hinglish (natural mix of Hindi and English)."""

    import concurrent.futures
    
    def call_ai_api():
        """Try OpenAI first (preferred), then Gemini as fallback with proper error handling"""
        api_errors = []
        user_lang = req.user_language or "en"
        
        # Try OpenAI first (preferred for better explanations)
        if OPENAI_AVAILABLE:
            try:
                logger.info(f"Attempting OpenAI API call in language: {user_lang}...")
                system_msg = "You are an intelligent assistant that explains missed calls in a clear, detailed, and helpful way. Provide comprehensive explanations with reasoning. Never hallucinate - if context is insufficient, clearly state so. Be respectful, concise, and actionable."
                result = call_openai_api(prompt, system_msg, max_tokens=500, user_language=user_lang)
                logger.info("OpenAI API successful!")
                return result
            except Exception as openai_err:
                logger.warning(f"OpenAI API failed: {str(openai_err)}")
                api_errors.append(f"OpenAI: {str(openai_err)}")
        
        # Fallback to Gemini
        if GEMINI_AVAILABLE:
            try:
                logger.info("Attempting Gemini API call as fallback...")
                result = call_gemini_api(prompt, user_lang)
                logger.info("Gemini API successful!")
                return result
            except Exception as gemini_err:
                logger.warning(f"Gemini API failed: {str(gemini_err)}")
                api_errors.append(f"Gemini: {str(gemini_err)}")
        
        # If both fail, raise error with details
        error_msg = "All AI APIs failed: " + " | ".join(api_errors) if api_errors else "No AI API available"
        logger.error(error_msg)
        raise Exception(error_msg)

    try:
        # Execute with timeout using ThreadPoolExecutor
        logger.info(f"Starting API call for {state} state. OpenAI: {OPENAI_AVAILABLE}, Gemini: {GEMINI_AVAILABLE}")
        with concurrent.futures.ThreadPoolExecutor() as executor:
            future = executor.submit(call_ai_api)
            explanation = future.result(timeout=30)  # Increased timeout to 30 seconds
        
        # Validate explanation is not empty or generic
        if not explanation or len(explanation.strip()) < 20:
            logger.warning(f"Received very short explanation: {explanation}")
            raise Exception("API returned an empty or too short explanation")
        
        logger.info(f"Successfully received explanation of length: {len(explanation)}")
        logger.info(f"Explanation preview: {explanation[:100]}...")
        
        # Prepare SMS content for response
        sms_response = None
        if sms_content:
            sms_response = [sms['content'] for sms in sms_content]
        
        # Extract suggested action from explanation
        suggested_action = "Check your recent messages"
        if "call back" in explanation.lower():
            suggested_action = "Call back immediately"
        elif "ignore" in explanation.lower():
            suggested_action = "Safe to ignore"
        elif "follow up" in explanation.lower():
            suggested_action = "Follow up with caller"
        
        return {
            "explanation": explanation,
            "state": state,
            "caller_info": {
                "label": enriched_data.get('caller_label'),
                "category": enriched_data.get('category', 'unknown'),
                "is_known": enriched_data.get('is_known', False),
                "description": enriched_data.get('description')
            },
            "suggested_action": suggested_action,
            "disclaimer": "This is an AI-generated explanation based on available context.",
            "metadata": enriched_data,
            "sms_content": sms_response
        }
    except Exception as e:
        import traceback
        error_details = str(e)
        logger.error(f"API Error in explain endpoint: {error_details}")
        logger.error(f"OpenAI Available: {OPENAI_AVAILABLE}, Gemini Available: {GEMINI_AVAILABLE}")
        logger.error(f"Full traceback: {traceback.format_exc()}")
        
        # Return the correct state even when API fails
        fallback_explanation = f"Unable to generate AI explanation due to API error: {error_details}. Please check your API keys and try again."
        if state == "STRONG_CONTEXT":
            fallback_explanation = f"This appears to be a {enriched_data.get('caller_label', 'business')} call. Based on available context, this might be important. (API Error: {error_details})"
        elif state == "WEAK_CONTEXT":
            fallback_explanation = f"This might be a {enriched_data.get('caller_label', 'caller')}. Limited context available. (API Error: {error_details})"
        
        sms_response = None
        if sms_content:
            sms_response = [sms['content'] for sms in sms_content]
        
        return {
            "explanation": fallback_explanation,
            "state": state,
            "caller_info": {
                "label": enriched_data.get('caller_label'),
                "category": enriched_data.get('category', 'unknown'),
                "is_known": enriched_data.get('is_known', False)
            },
            "suggested_action": "Check your recent messages or callback",
            "error": error_details,
            "disclaimer": f"AI explanation unavailable. This is a fallback response based on available context. Error: {error_details}",
            "metadata": enriched_data,
            "sms_content": sms_response
        }

@app.get("/health")
async def health_check():
    return {"status": "healthy"}

@app.get("/api-status")
async def api_status():
    """Check API configuration status"""
    openai_key = os.getenv("OPENAI_API_KEY", "")
    gemini_key = os.getenv("GEMINI_API_KEY", "")
    return {
        "openai_available": OPENAI_AVAILABLE,
        "openai_sdk_version": "new" if NEW_OPENAI_SDK else "old",
        "gemini_available": GEMINI_AVAILABLE,
        "openai_key_set": bool(openai_key) and openai_key != "your_openai_api_key_here",
        "gemini_key_set": bool(gemini_key),
        "openai_key_preview": openai_key[:10] + "..." if openai_key and len(openai_key) > 10 else "not set"
    }

@app.post("/speech_to_text")
async def speech_to_text(file: UploadFile = File(...)):
    """Convert speech audio to text"""
    try:
        # Read the uploaded file
        audio_bytes = await file.read()
        
        # Save to temporary file with original format
        file_extension = file.filename.split('.')[-1].lower() if file.filename else 'wav'
        with tempfile.NamedTemporaryFile(delete=False, suffix=f'.{file_extension}') as temp_input:
            temp_input.write(audio_bytes)
            temp_input.flush()
            temp_input_path = temp_input.name
        
        try:
            # Convert to WAV using pydub
            audio = AudioSegment.from_file(temp_input_path)
            
            # Create a temporary WAV file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.wav') as temp_wav:
                wav_path = temp_wav.name
            
            audio.export(wav_path, format='wav')
            
            # Perform speech recognition
            recognizer = sr.Recognizer()
            with sr.AudioFile(wav_path) as source:
                audio_data = recognizer.record(source)
                try:
                    text = recognizer.recognize_google(audio_data)
                except sr.UnknownValueError:
                    return {"error": "Could not understand audio"}
                except sr.RequestError as e:
                    return {"error": f"Could not request results from speech recognition service; {e}"}
            
            # Clean up temporary files
            try:
                os.remove(temp_input_path)
                os.remove(wav_path)
            except:
                pass
                
            return {"text": text}
        except Exception as e:
            # Clean up if conversion fails
            try:
                os.remove(temp_input_path)
            except:
                pass
            raise e
    except Exception as e:
        return {"error": str(e)}

@app.post("/analyze_sms")
async def analyze_sms_endpoint(request: dict):
    """Endpoint to analyze a specific SMS and provide context"""
    phone_number = request.get("phone_number", "")
    sms_text = request.get("sms_text", "")
    user_language = request.get("user_language", "en")
    
    if not OPENAI_AVAILABLE and not GEMINI_AVAILABLE:
        return {
            "explanation": "SMS analysis unavailable due to missing API configuration. This appears to be a message from " + phone_number + ".",
            "disclaimer": "AI analysis unavailable due to missing API configuration."
        }
    
    prompt = f"""Analyze this SMS message from {phone_number} and explain what the call might be about:
    
    SMS Content: {sms_text}
    
    Provide a clear explanation in simple {user_language} (use Hinglish if Hindi is requested).
    Be concise and helpful for an Indian user."""

    import concurrent.futures
    
    def call_ai_api():
        """Try OpenAI first (preferred), then Gemini for SMS analysis"""
        if OPENAI_AVAILABLE:
            logger.info(f"Making SMS API call in language: {user_language}")
            logger.info(f"SMS Prompt length: {len(prompt)}")
            try:
                system_msg = "You are an intelligent assistant that analyzes SMS messages and explains potential call reasons in detail. Provide comprehensive explanations with reasoning. Never hallucinate. Be respectful, concise, and actionable."
                return call_openai_api(prompt, system_msg, max_tokens=300, user_language=user_language)
            except Exception as e:
                logger.warning(f"OpenAI API failed, trying Gemini: {str(e)}")
                if GEMINI_AVAILABLE:
                    return call_gemini_api(prompt, user_language)
                raise e
        elif GEMINI_AVAILABLE:
            logger.info(f"Making Gemini SMS API call")
            return call_gemini_api(prompt, user_language)
        else:
            raise Exception("No AI API available")

    try:
        # Execute with timeout using ThreadPoolExecutor
        with concurrent.futures.ThreadPoolExecutor() as executor:
            future = executor.submit(call_ai_api)
            explanation = future.result(timeout=15)  # 15 second timeout
        
        return {
            "explanation": explanation,
            "disclaimer": "This is an AI-generated explanation based on the SMS content."
        }
    except Exception as e:
        import traceback
        print(f"API Error: {str(e)}")
        print(traceback.format_exc())  # Print full traceback for debugging
        return {"error": str(e)}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
