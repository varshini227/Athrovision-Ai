ArthroVision AI: Intelligent Surgical Video Transcription

ArthroVision AI is an AI-powered surgical assistant designed to transform passive arthroscopic video recordings into structured, searchable, and actionable medical insights. 
By leveraging Computer Vision and Large Language Models, the system automates clinical documentation and enhances medical education.

🚀 Problem Statement
Arthroscopic surgery recordings are valuable data, but converting them into structured reports is currently manual and time-consuming.
Important surgical insights often remain unorganized, leading to underutilization for both clinical records and student learning.

✨ Key Features
Intelligent Phase Detection: Automatically identifies surgical phases (e.g., Portal Establishment, Fixation) with precise timestamps.
Automated Clinical Reporting: Generates professional operative notes including findings and techniques.
Interactive Visualization: A web-based dashboard with a synchronized video player and "Jump-to-Moment" navigation.
Patient-Friendly Summaries: Simplifies complex medical jargon into easy-to-understand recovery guides.

Technology Stack

Frontend: HTML, CSS, JavaScript (Responsive UI).
Backend: FastAPI (Python) for high-performance API orchestration.
Computer Vision: OpenCV for automated frame extraction and temporal analysis.
AI Engine:Gemini api and model gemini 2.5 flash for low-latency clinical reasoning.


Data Validation: Pydantic for strict medical data integrity.
System ArchitectureVideo Upload: User uploads arthroscopy footage (up to 500MB).
Frame Extraction: OpenCV extracts representative frames at specified intervals.
AI Analysis: Multimodal analysis identifies patterns, objects, and surgical events.
Report Generation: Structured clinical and patient reports are generated.
Interactive UI: Results are presented with timestamp-based video navigation.

🛡️ Privacy & SecurityData Protection: Processes videos in a secure local environment.
Transient Storage: Temporary frames and files are deleted after analysis.
Anonymization: No personal patient data is required; analysis focuses strictly on surgical content
