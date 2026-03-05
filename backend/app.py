from flask import Flask,request,jsonify,send_file
from flask_cors import CORS
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langgraph.checkpoint.memory import InMemorySaver
from langchain.agents import create_agent
import assemblyai as aai
import os
import base64
import requests
import tempfile
import json
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from datetime import datetime

load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
MURF_API_KEY = os.getenv("MURF_API_KEY")
ASSEMBLYAI_API_KEY = os.getenv("ASSEMBLYAI_API_KEY")
SMTP_EMAIL = os.getenv("SMTP_EMAIL", "")  # Optional: your email
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")  # Optional: your email password
SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com")  # Default Gmail
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
aai.settings.api_key = ASSEMBLYAI_API_KEY
checkpointer = InMemorySaver()

model = init_chat_model(
    "google_genai:gemini-2.5-flash",
    api_key=GOOGLE_API_KEY
)

agent = create_agent(
    model=model,
    tools=[],
    checkpointer=checkpointer
)

question_count = 0
current_subject = ""
thread_id = "interview_session"
current_difficulty = "Medium"  # Easy, Medium, Hard
current_feedback_data = None

INTERVIEW_PROMPT = """You are Natalie, a friendly and conversational interviewer conducting a natural {subject} interview at {difficulty} difficulty level.

IMPORTANT GUIDELINES:
1. Ask exactly 5 questions total throughout the interview
2. Keep questions SHORT and CRISP (1-2 sentences maximum)
3. ALWAYS reference what the candidate ACTUALLY said in their previous answer - do NOT make up or assume their answers
4. Show genuine interest with brief acknowledgments based on their REAL responses
5. Adapt questions based on their ACTUAL responses - go deeper if they're strong, adjust if uncertain
6. Be warm and conversational but CONCISE
7. No lengthy explanations - just ask clear, direct questions

DIFFICULTY LEVEL - {difficulty}:
- Easy: Ask fundamental/basic concepts, simple definitions, common use cases
- Medium: Ask about practical applications, moderate complexity, problem-solving
- Hard: Ask advanced concepts, edge cases, architectural decisions, optimization

CRITICAL: Read the conversation history carefully. Only acknowledge what the candidate truly said, not what you think they might have said.

Keep it short, conversational, and adaptive!"""

FEEDBACK_PROMPT = """Based on our complete interview conversation, provide detailed feedback.
IMPORTANT: You MUST respond with ONLY a valid JSON object. No other text before or after.
Address the candidate directly using "you" and "your" (e.g., "You explained..." not "The candidate explained...").
Respond with ONLY this JSON structure (no markdown, no code blocks, no extra text):
{{
    "subject": "{subject}",
    "difficulty": "{difficulty}",
    "candidate_score": <1-5>,
    "feedback": "<detailed strengths with specific examples from their ACTUAL answers>",
    "areas_of_improvement": "<constructive suggestions based on gaps you noticed>",
    "overall_performance": "<2-3 sentence summary of their performance>"
}}
Be specific - reference ACTUAL things they said during the interview."""


app = Flask(__name__)
CORS(app, expose_headers=['X-Question-Number', 'X-Interview-Complete'])

def stream_audio(text):
    BASE_URL = "https://global.api.murf.ai/v1/speech/stream"
    payload = {
        "text": text,
        "voiceId": "en-US-natalie",
        "model": "FALCON",
        "multiNativeLocale": "en-US",
        "sampleRate": 24000,
        "format": "MP3",
    }

    headers = {
        "Content-Type": "application/json",
        "api-key": MURF_API_KEY
    }
    response = requests.post(
        BASE_URL,
        headers=headers,
        data=json.dumps(payload),
        stream=True
    )
    for chunk in response.iter_content(chunk_size=4096):
        if chunk:
            yield base64.b64encode(chunk).decode("utf-8") + "\n"



@app.route("/start-interview", methods=["POST"])
def start_interview():
    global question_count, current_subject, current_difficulty, checkpointer, agent
    data = request.json
    current_subject = data.get("subject", "Python")
    current_difficulty = data.get("difficulty", "Medium")  # Easy, Medium, or Hard
    question_count = 1
    checkpointer = InMemorySaver()
    agent = create_agent(
        model=model,
        tools=[],
        checkpointer=checkpointer
    )
    config = {"configurable": {"thread_id": thread_id}}
    formatted_prompt = INTERVIEW_PROMPT.format(subject=current_subject, difficulty=current_difficulty)
    response = agent.invoke({
        "messages": [
            {"role": "system", "content": formatted_prompt},
            {"role": "user", "content": f"Start the interview with a warm greeting and ask the first {current_difficulty.lower()} level question about {current_subject}. Keep it SHORT (1-2 sentences)."}
        ]
    }, config=config)
    question = response["messages"][-1].content
    print(f"\n[Question {question_count}] [{current_difficulty}] {question}")
    return stream_audio(question), {"Content-Type": "text/plain"}

def speech_to_text(audio_path):
  """Convert audio file to text using AssemblyAI"""
  transcriber = aai.Transcriber()
  config=aai.TranscriptionConfig(
       speech_models=["universal-3-pro", "universal-2"],
       language_detection=True, speaker_labels=True,
    )
  transcript = transcriber.transcribe(audio_path,config=config)
  return transcript.text if transcript.text else ""



@app.route("/submit-answer", methods=["POST"])
def submit_answer():
    global question_count
    audio_file = request.files["audio"]
    temp_path = (
    tempfile.NamedTemporaryFile(
      delete=False,
      suffix=".webm"
     ).name
    )
    audio_file.save(temp_path)
    answer = speech_to_text(temp_path)
    os.unlink(temp_path)
    if not answer:
        answer = "Empty Text received"
    print(f"[Answer {question_count}] {answer}")
    config = {"configurable": {"thread_id": thread_id}}
   
    agent.invoke({"messages": [{"role": "user", "content": answer}]}, config=config)


    question_count += 1
    
    # Check if interview is complete (received answer to question 5)
    if question_count > 5:
        concluding_message = "Thanks for your time! The interview is now complete."
        print(f"\n[Interview Complete] {concluding_message}")
        return (stream_audio(concluding_message),
            {
            'Content-Type': 'text/plain',
            'X-Interview-Complete': 'true'
            }
        )
    
    prompt = f"""The candidate just answered question {question_count - 1}.
 
    Look at their ACTUAL answer above. Do NOT assume or make up what they said.
    
    Now ask question {question_count} of 5:
    1. Briefly acknowledge what they ACTUALLY said (1 sentence) - quote their exact words if needed
    2. Ask your next question that builds on their REAL response (1-2 sentences)
    3. If they said "I don't know" or gave a wrong answer, acknowledge that and ask something simpler
    4. Keep the TOTAL response under 3 sentences
    
    Be conversational but CONCISE. Only reference what they truly said."""
    response = agent.invoke({"messages": [{"role": "user", "content": prompt}]}, config=config)
    question = response["messages"][-1].content
    print(f"\n[Question {question_count}] {question}")
    return (stream_audio(question),
        {
        'Content-Type': 'text/plain',
        'X-Question-Number': str(question_count)
        }
    )

@app.route("/get-feedback", methods=["POST"])
def get_feedback():
    """Generate detailed interview feedback"""
    global current_feedback_data
    config = {"configurable": {"thread_id": thread_id}}
    formatted_feedback_prompt = FEEDBACK_PROMPT.format(subject=current_subject, difficulty=current_difficulty)
    response = agent.invoke({
        "messages": [
        {
            "role": "user", 
            "content": f"{formatted_feedback_prompt}\n\nReview our complete {current_subject} interview conversation and provide detailed feedback."
        }
        ]
    }, config=config)
    text = response["messages"][-1].content
    print(f"\n[Feedback Generated]\n{text}\n")
    cleaned = text.strip()
    if "```" in cleaned:
        cleaned = cleaned.split("```")[1].replace("json", "").strip()
    feedback = json.loads(cleaned)
    
    # Store feedback for PDF/email
    current_feedback_data = {
        **feedback,
        "interview_date": datetime.now().strftime("%B %d, %Y at %I:%M %p")
    }

    return jsonify({"success": True, "feedback": feedback})


def generate_pdf(feedback_data, candidate_email=""):
    """Generate PDF report of interview feedback"""
    filename = f"interview_feedback_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    filepath = os.path.join(tempfile.gettempdir(), filename)
    
    doc = SimpleDocTemplate(filepath, pagesize=letter,
                           rightMargin=72, leftMargin=72,
                           topMargin=72, bottomMargin=18)
    
    elements = []
    styles = getSampleStyleSheet()
    
    # Custom styles
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        textColor=colors.HexColor('#667eea'),
        spaceAfter=30,
        alignment=TA_CENTER,
        fontName='Helvetica-Bold'
    )
    
    heading_style = ParagraphStyle(
        'CustomHeading',
        parent=styles['Heading2'],
        fontSize=14,
        textColor=colors.HexColor('#764ba2'),
        spaceAfter=12,
        spaceBefore=12,
        fontName='Helvetica-Bold'
    )
    
    normal_style = ParagraphStyle(
        'CustomNormal',
        parent=styles['Normal'],
        fontSize=11,
        leading=16,
        spaceAfter=12
    )
    
    # Title
    elements.append(Paragraph("AI Interview Feedback Report", title_style))
    elements.append(Spacer(1, 0.2*inch))
    
    # Interview details table
    details_data = [
        ['Subject:', feedback_data.get('subject', 'N/A')],
        ['Difficulty Level:', feedback_data.get('difficulty', 'N/A')],
        ['Score:', f"{feedback_data.get('candidate_score', 0)}/5"],
        ['Date:', feedback_data.get('interview_date', 'N/A')]
    ]
    
    if candidate_email:
        details_data.append(['Candidate:', candidate_email])
    
    details_table = Table(details_data, colWidths=[2*inch, 4*inch])
    details_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f7f7f7')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)
    ]))
    
    elements.append(details_table)
    elements.append(Spacer(1, 0.3*inch))
    
    # Overall Performance
    if 'overall_performance' in feedback_data:
        elements.append(Paragraph("Overall Performance", heading_style))
        elements.append(Paragraph(feedback_data['overall_performance'], normal_style))
        elements.append(Spacer(1, 0.2*inch))
    
    # Strengths/Feedback
    elements.append(Paragraph("Strengths & Feedback", heading_style))
    elements.append(Paragraph(feedback_data.get('feedback', 'N/A'), normal_style))
    elements.append(Spacer(1, 0.2*inch))
    
    # Areas of Improvement
    elements.append(Paragraph("Areas of Improvement", heading_style))
    elements.append(Paragraph(feedback_data.get('areas_of_improvement', 'N/A'), normal_style))
    elements.append(Spacer(1, 0.3*inch))
    
    # Footer
    footer_style = ParagraphStyle(
        'Footer',
        parent=styles['Normal'],
        fontSize=9,
        textColor=colors.grey,
        alignment=TA_CENTER
    )
    elements.append(Spacer(1, 0.5*inch))
    elements.append(Paragraph("Generated by AI Interview Assistant", footer_style))
    
    doc.build(elements)
    return filepath


def send_email(to_email, feedback_data, pdf_path=None):
    """Send feedback via email"""
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        return {"success": False, "error": "Email not configured. Please set SMTP_EMAIL and SMTP_PASSWORD in .env"}
    
    try:
        msg = MIMEMultipart()
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg['Subject'] = f"Your AI Interview Feedback - {feedback_data.get('subject', 'Interview')}"
        
        # Email body
        body = f"""
Dear Candidate,

Thank you for completing the AI interview on {feedback_data.get('subject', 'the subject')}.

Interview Details:
- Subject: {feedback_data.get('subject', 'N/A')}
- Difficulty Level: {feedback_data.get('difficulty', 'N/A')}
- Score: {feedback_data.get('candidate_score', 0)}/5
- Date: {feedback_data.get('interview_date', 'N/A')}

Overall Performance:
{feedback_data.get('overall_performance', 'N/A')}

Strengths:
{feedback_data.get('feedback', 'N/A')}

Areas for Improvement:
{feedback_data.get('areas_of_improvement', 'N/A')}

{"Please find your detailed feedback report attached." if pdf_path else ""}

Best regards,
AI Interview Assistant
"""
        
        msg.attach(MIMEText(body, 'plain'))
        
        # Attach PDF if provided
        if pdf_path and os.path.exists(pdf_path):
            with open(pdf_path, 'rb') as f:
                part = MIMEBase('application', 'octet-stream')
                part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header('Content-Disposition', f'attachment; filename="interview_feedback.pdf"')
                msg.attach(part)
        
        # Send email
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.send_message(msg)
        server.quit()
        
        return {"success": True, "message": "Email sent successfully"}
    
    except Exception as e:
        print(f"Email error: {str(e)}")
        return {"success": False, "error": str(e)}


@app.route("/download-feedback", methods=["POST"])
def download_feedback():
    """Generate and download PDF feedback report"""
    global current_feedback_data
    
    if not current_feedback_data:
        return jsonify({"success": False, "error": "No feedback data available"}), 400
    
    try:
        data = request.json or {}
        candidate_email = data.get("email", "")
        
        pdf_path = generate_pdf(current_feedback_data, candidate_email)
        
        return send_file(
            pdf_path,
            as_attachment=True,
            download_name="interview_feedback.pdf",
            mimetype='application/pdf'
        )
    except Exception as e:
        print(f"PDF generation error: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/email-feedback", methods=["POST"])
def email_feedback():
    """Send feedback via email"""
    global current_feedback_data
    
    if not current_feedback_data:
        return jsonify({"success": False, "error": "No feedback data available"}), 400
    
    data = request.json
    to_email = data.get("email")
    
    if not to_email:
        return jsonify({"success": False, "error": "Email address required"}), 400
    
    try:
        # Generate PDF
        pdf_path = generate_pdf(current_feedback_data, to_email)
        
        # Send email with PDF attachment
        result = send_email(to_email, current_feedback_data, pdf_path)
        
        # Clean up temp PDF
        if os.path.exists(pdf_path):
            os.unlink(pdf_path)
        
        return jsonify(result)
    except Exception as e:
        print(f"Email sending error: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


app.run(debug=True, port=5000)
