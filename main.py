from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pathlib import Path
import shutil
import json
import logging
import uvicorn
import re
import socket
from typing import List, Optional, Dict

from processor import VideoProcessor
from ai_processor import AIProcessor
from video_sync import VideoSyncAnalyzer, TimestampExplanation
from pdf import create_pdf

from Config import UPLOAD_DIR

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Pydantic Models
class PhaseInfo(BaseModel):
    phase_name: str
    start_timestamp: str
    end_timestamp: str
    description: str

class KeyMoment(BaseModel):
    timestamp: str
    description: str

class ClinicalReport(BaseModel):
    findings: str
    technique: str

class PatientSummary(BaseModel):
    what_happened: str = Field(..., alias="What happened")
    recovery_timeline: str = Field(..., alias="Recovery Timeline")

class AnalysisResponse(BaseModel):
    overview: str
    confidence: int = Field(default=75, ge=50, le=95)  # Default 75, valid range 50-95
    phases: List[PhaseInfo]
    instruments: List[str]
    key_moments: List[KeyMoment]
    clinical_report: ClinicalReport
    patient_summary: PatientSummary

class FrameData(BaseModel):
    frame_url: str
    phase_index: int
    timestamp: float
    phase_name: Optional[str] = None

class VideoAnalysisResult(BaseModel):
    ai_report: AnalysisResponse
    patient_summary: str
    frames: List[FrameData] = []
    pdf_path: Optional[str] = None
    video_filename: Optional[str] = None  # Add video filename for frontend player
    status: str = "success"


# Video Sync Models
class TimestampExplanationResponse(BaseModel):
    """Response model for timestamp-based explanation"""
    timestamp: str
    seconds: float
    title: str
    explanation: str
    medical_significance: str
    next_action: Optional[str] = None


class VideoSyncRequest(BaseModel):
    """Request for video sync explanation"""
    video_analysis: Dict  # Complete analysis result
    timestamp: str  # Timestamp in MM:SS format


def _sanitize_clinical_text(text: str) -> str:
    """Remove any HTML markup or incomplete HTML attributes from clinical report text."""
    if not isinstance(text, str):
        return str(text)
    
    # Remove any span tags with data-category attribute (glossary artifacts)
    text = re.sub(r'<span[^>]*data-category[^>]*>', '', text)
    # Remove any other incomplete HTML attributes
    text = re.sub(r'(\w+)"\s+data-category[^>]*>', r'\1', text)
    text = re.sub(r'style="[^"]*position:\s*relative[^"]*"', '', text)
    # Remove any lingering span tags
    text = re.sub(r'</?span[^>]*>', '', text)
    # Remove excessive whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    
    return text


def _extract_timestamp_and_description(text: str) -> KeyMoment:
    """Convert free-form key moment text into structured timestamp/description."""
    if not isinstance(text, str):
        return KeyMoment(timestamp="00:00", description=str(text))

    match = re.search(r"(\d{1,2}:\d{2})", text)
    timestamp = match.group(1) if match else "00:00"
    description = text.strip()
    if match:
        description = re.sub(r"\s*at\s*\d{1,2}:\d{2}\s*$", "", description, flags=re.IGNORECASE).strip()
    return KeyMoment(timestamp=timestamp, description=description)


def _normalize_analysis_result(ai_result: dict) -> dict:
    """Normalize common model output variations to match AnalysisResponse schema."""
    if not isinstance(ai_result, dict):
        return ai_result

    normalized = dict(ai_result)

    # Normalize clinical_report key names like Findings/Technique
    clinical_report = normalized.get("clinical_report")
    if isinstance(clinical_report, str):
        findings_match = re.search(r"findings\s*:\s*(.*?)(?:\n\s*technique\s*:|$)", clinical_report, flags=re.IGNORECASE | re.DOTALL)
        technique_match = re.search(r"technique\s*:\s*(.*)$", clinical_report, flags=re.IGNORECASE | re.DOTALL)
        normalized["clinical_report"] = {
            "findings": findings_match.group(1).strip() if findings_match else clinical_report.strip(),
            "technique": technique_match.group(1).strip() if technique_match else "Not specified"
        }
        clinical_report = normalized.get("clinical_report")

    if isinstance(clinical_report, dict):
        if "findings" not in clinical_report and "Findings" in clinical_report:
            clinical_report["findings"] = clinical_report.get("Findings")
        if "technique" not in clinical_report and "Technique" in clinical_report:
            clinical_report["technique"] = clinical_report.get("Technique")
        # Sanitize findings and technique text to remove any HTML markup
        if "findings" in clinical_report:
            clinical_report["findings"] = _sanitize_clinical_text(clinical_report["findings"])
        if "technique" in clinical_report:
            clinical_report["technique"] = _sanitize_clinical_text(clinical_report["technique"])
        normalized["clinical_report"] = clinical_report

    # Normalize key_moments when model returns list[str] instead of list[{timestamp, description}]
    key_moments = normalized.get("key_moments")
    if isinstance(key_moments, list):
        fixed_moments = []
        for item in key_moments:
            if isinstance(item, dict):
                # Sanitize description
                if "description" in item:
                    item["description"] = _sanitize_clinical_text(item["description"])
                fixed_moments.append(item)
            else:
                moment = _extract_timestamp_and_description(str(item))
                # Sanitize the extracted description
                moment.description = _sanitize_clinical_text(moment.description)
                fixed_moments.append(moment.model_dump())
        normalized["key_moments"] = fixed_moments

    # Normalize instruments if returned as comma-separated string
    instruments = normalized.get("instruments")
    if isinstance(instruments, str):
        normalized["instruments"] = [x.strip() for x in instruments.split(",") if x.strip()]
    # Sanitize instrument names
    if isinstance(instruments, list):
        normalized["instruments"] = [_sanitize_clinical_text(inst) for inst in instruments]

    # Sanitize overview text
    if "overview" in normalized:
        normalized["overview"] = _sanitize_clinical_text(normalized["overview"])
    
    # Sanitize phase descriptions
    phases = normalized.get("phases")
    if isinstance(phases, list):
        for phase in phases:
            if isinstance(phase, dict) and "description" in phase:
                phase["description"] = _sanitize_clinical_text(phase["description"])

    # Normalize patient_summary key shapes
    patient_summary = normalized.get("patient_summary")
    if isinstance(patient_summary, str):
        happened_match = re.search(r"what happened\s*:\s*(.*?)(?:\n\s*recovery timeline\s*:|$)", patient_summary, flags=re.IGNORECASE | re.DOTALL)
        recovery_match = re.search(r"recovery timeline\s*:\s*(.*)$", patient_summary, flags=re.IGNORECASE | re.DOTALL)
        normalized["patient_summary"] = {
            "What happened": happened_match.group(1).strip() if happened_match else patient_summary.strip(),
            "Recovery Timeline": recovery_match.group(1).strip() if recovery_match else "Follow doctor guidance and rehabilitation plan."
        }
        patient_summary = normalized.get("patient_summary")

    if isinstance(patient_summary, dict):
        if "What happened" not in patient_summary and "what_happened" in patient_summary:
            patient_summary["What happened"] = patient_summary.get("what_happened")
        if "Recovery Timeline" not in patient_summary and "recovery_timeline" in patient_summary:
            patient_summary["Recovery Timeline"] = patient_summary.get("recovery_timeline")
        # Sanitize patient summary text
        if "What happened" in patient_summary:
            patient_summary["What happened"] = _sanitize_clinical_text(patient_summary["What happened"])
        if "Recovery Timeline" in patient_summary:
            patient_summary["Recovery Timeline"] = _sanitize_clinical_text(patient_summary["Recovery Timeline"])
        normalized["patient_summary"] = patient_summary

    # Normalize confidence - ensure it's an integer between 50-95
    confidence = normalized.get("confidence")
    if confidence is None or confidence == "" or (isinstance(confidence, str) and confidence.lower() == "none"):
        logger.warning("⚠️ AI returned null/missing confidence. Using default value 75.")
        normalized["confidence"] = 75
    else:
        try:
            conf_int = int(float(str(confidence).strip()))
            # Clamp to valid range
            if conf_int < 50:
                conf_int = 50
            elif conf_int > 95:
                conf_int = 95
            normalized["confidence"] = conf_int
        except (ValueError, TypeError):
            logger.warning(f"⚠️ Could not parse confidence value '{confidence}'. Using default 75.")
            normalized["confidence"] = 75

    return normalized


def _scale_timestamps(analysis_result: dict, actual_duration_seconds: float) -> dict:
    """
    Scale AI-generated timestamps to match actual video duration.
    
    AI generates timestamps assuming ~24:30 (1470 seconds) video.
    This function scales them proportionally to the actual video duration.
    
    Args:
        analysis_result: The AI analysis result with timestamps
        actual_duration_seconds: Actual video duration in seconds
    
    Returns:
        Analysis result with scaled timestamps
    """
    if actual_duration_seconds <= 0:
        logger.warning("⚠️ Invalid duration for timestamp scaling. Returning unscaled timestamps.")
        return analysis_result
    
    # Default AI template assumes ~24:30 video = 1470 seconds
    DEFAULT_AI_DURATION = 1470  # 24:30 in seconds
    
    # Calculate scale factor
    scale_factor = actual_duration_seconds / DEFAULT_AI_DURATION
    
    logger.info(f"📊 Scaling timestamps: {actual_duration_seconds}s / {DEFAULT_AI_DURATION}s = {scale_factor:.4f}x")
    
    def _timestamp_str_to_seconds(ts_str: str) -> float:
        """Convert MM:SS or MM:SS:SS to total seconds"""
        try:
            parts = ts_str.split(':')
            if len(parts) == 2:
                minutes, seconds = int(parts[0]), int(parts[1])
                return minutes * 60 + seconds
            elif len(parts) == 3:
                minutes, seconds, centiseconds = int(parts[0]), int(parts[1]), int(parts[2])
                return minutes * 60 + seconds + centiseconds / 100.0
            else:
                return 0.0
        except (ValueError, IndexError):
            logger.warning(f"⚠️ Could not parse timestamp: {ts_str}")
            return 0.0
    
    def _seconds_to_timestamp_str(total_seconds: float) -> str:
        """Convert seconds to MM:SS format"""
        total_seconds = max(0, total_seconds)  # Ensure non-negative
        minutes = int(total_seconds // 60)
        seconds = int(total_seconds % 60)
        return f"{minutes:02d}:{seconds:02d}"
    
    result = dict(analysis_result)
    
    # Scale phase timestamps
    if "phases" in result and isinstance(result["phases"], list):
        logger.info(f"🔄 Scaling {len(result['phases'])} phases:")
        for phase in result["phases"]:
            if "start_timestamp" in phase:
                old_ts = phase["start_timestamp"]
                old_seconds = _timestamp_str_to_seconds(old_ts)
                new_seconds = old_seconds * scale_factor
                new_ts = _seconds_to_timestamp_str(new_seconds)
                logger.info(f"   {phase.get('phase_name', 'Unknown')}: {old_ts} → {new_ts} ({old_seconds:.1f}s → {new_seconds:.1f}s)")
                phase["start_timestamp"] = new_ts
            
            if "end_timestamp" in phase:
                old_ts = phase["end_timestamp"]
                old_seconds = _timestamp_str_to_seconds(old_ts)
                new_seconds = old_seconds * scale_factor
                new_ts = _seconds_to_timestamp_str(new_seconds)
                phase["end_timestamp"] = new_ts
    
    # Scale key_moments timestamps
    if "key_moments" in result and isinstance(result["key_moments"], list):
        logger.info(f"🔄 Scaling {len(result['key_moments'])} key moments:")
        for moment in result["key_moments"]:
            if "timestamp" in moment:
                old_ts = moment["timestamp"]
                old_seconds = _timestamp_str_to_seconds(old_ts)
                new_seconds = old_seconds * scale_factor
                new_ts = _seconds_to_timestamp_str(new_seconds)
                logger.info(f"   {old_ts} → {new_ts}")
                moment["timestamp"] = new_ts
    
    logger.info(f"✅ Timestamps scaled successfully")
    return result


app = FastAPI(
    title="AI Arthroscopy Analyzer",
    description="Analyzes arthroscopy videos using AI and returns structured surgical analysis",
    version="1.0.0"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins for local development
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Setup static files for serving frames
FRAMES_DIR = UPLOAD_DIR / "frames"
FRAMES_DIR.mkdir(exist_ok=True, parents=True)

# Use absolute paths for StaticFiles mounts
UPLOAD_DIR_ABS = UPLOAD_DIR.resolve()
FRAMES_DIR_ABS = FRAMES_DIR.resolve()

logger.info(f"Upload directory: {UPLOAD_DIR_ABS}")
logger.info(f"Frames directory: {FRAMES_DIR_ABS}")

video_processor = VideoProcessor()
ai_processor = AIProcessor()

ALLOWED_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}
MAX_FILE_SIZE = 500 * 1024 * 1024  # 500MB


@app.get("/health")
def health_check():
    return {"status": "healthy", "service": "AI Arthroscopy Analyzer"}


@app.post("/test-upload")
async def test_upload(file: UploadFile = File(...)):
    """Quick test endpoint to verify file upload works"""
    logger.info(f"✅ TEST ENDPOINT: File received: {file.filename}")
    return {"test": "ok", "filename": file.filename}


@app.get("/debug/uploads")
def debug_uploads():
    """Debug endpoint to list uploaded files"""
    try:
        files = list(UPLOAD_DIR_ABS.glob("*"))
        file_info = []
        for f in files:
            if f.is_file():
                file_info.append({
                    "name": f.name,
                    "size": f.stat().st_size,
                    "path": str(f),
                    "url": f"/uploads/{f.name}"
                })
        return {
            "upload_dir": str(UPLOAD_DIR_ABS),
            "files": file_info,
            "count": len(file_info)
        }
    except Exception as e:
        return {"error": str(e)}


@app.post("/analyze-video", response_model=VideoAnalysisResult)
async def analyze_video(file: UploadFile = File(...)):
    """
    Upload an arthroscopy video for AI analysis.
    
    Returns structured JSON with:
    - overview, phases, instruments, key_moments
    - clinical_report, patient_summary
    """
    temp_files = []
    
    try:
        # Validate file
        if not file.filename:
            raise HTTPException(status_code=400, detail="No filename provided")
        
        file_ext = Path(file.filename).suffix.lower()
        if file_ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=400, 
                detail=f"Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}"
            )
        
        # Check file size
        file_size = len(await file.read())
        await file.seek(0)  # Reset file pointer
        
        if file_size > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413, 
                detail=f"File too large. Max size: {MAX_FILE_SIZE / (1024*1024):.0f}MB"
            )
        
        if file_size == 0:
            raise HTTPException(status_code=400, detail="File is empty")
        
        logger.info(f"Processing video: {file.filename} ({file_size / (1024*1024):.2f}MB)")
        
        # Save uploaded file
        UPLOAD_DIR.mkdir(exist_ok=True)
        FRAMES_DIR.mkdir(exist_ok=True)
        video_path = UPLOAD_DIR / file.filename
        # NOTE: Do NOT add video_path to temp_files - we want to keep it for the player!
        # Only temporary processing files should be cleaned up
        
        with open(video_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        
        logger.info(f"✓ Video saved to: {video_path}")
        
        # Extract frames
        logger.info("Extracting frames...")
        try:
            extracted = video_processor.extract_frames(str(video_path), str(FRAMES_DIR))
            if not extracted.get("frame_paths"):
                raise HTTPException(
                    status_code=400, 
                    detail="No frames extracted. Video may be corrupted or incompatible."
                )
        except Exception as e:
            logger.error(f"Frame extraction failed: {str(e)}")
            raise HTTPException(status_code=400, detail=f"Frame extraction failed: {str(e)}")
        
        # Analyze frames with AI
        logger.info("Running AI analysis...")
        try:
            # Pass video metadata for fallback analysis
            video_metadata = {
                "total_frames": extracted.get("total_frames", 0),
                "duration_seconds": extracted.get("duration_seconds", 0),
                "fps": extracted.get("fps", 0)
            }
            logger.info(f"🎬 VIDEO METADATA - Frames: {video_metadata['total_frames']}, Duration: {video_metadata['duration_seconds']:.2f}s, FPS: {video_metadata['fps']:.2f}")
            ai_result_text = ai_processor.analyze_frames(
                extracted["frame_paths"], 
                video_metadata=video_metadata
            )
            
            if not ai_result_text:
                raise HTTPException(
                    status_code=503,
                    detail="AI analysis service temporarily unavailable. Please check your Gemini API key and quota at https://ai.google.dev/rate-limit"
                )
            
            # Parse JSON from AI response (handle markdown-wrapped JSON)
            def extract_json_from_response(response_text: str) -> dict:
                """Extract and parse JSON from various response formats"""
                import re
                
                logger.info(f"📋 Extracting JSON from {len(response_text)} char response...")
                
                # Try direct JSON parse first
                try:
                    return json.loads(response_text)
                except json.JSONDecodeError:
                    pass
                
                # Method 1: Look for JSON in markdown code blocks with ```json
                match = re.search(r'```json\s*(.*?)\s*```', response_text, re.DOTALL)
                if match:
                    json_str = match.group(1).strip()
                    logger.info(f"✓ Found JSON in ```json code block ({len(json_str)} chars)")
                    try:
                        return json.loads(json_str)
                    except json.JSONDecodeError as e:
                        logger.warning(f"  Parse failed: {str(e)[:80]}")
                
                # Method 2: Look for JSON in generic ``` code blocks
                match = re.search(r'```\s*(.*?)\s*```', response_text, re.DOTALL)
                if match:
                    json_str = match.group(1).strip()
                    logger.info(f"✓ Found JSON in generic ``` code block ({len(json_str)} chars)")
                    try:
                        return json.loads(json_str)
                    except json.JSONDecodeError as e:
                        logger.warning(f"  Parse failed: {str(e)[:80]}")
                
                # Method 3: Find standalone JSON object using balanced brace matching
                logger.info("🔍 Attempting to find JSON using balanced brace matching...")
                brace_count = 0
                in_string = False
                escape_next = False
                start_idx = -1
                
                for i, char in enumerate(response_text):
                    if escape_next:
                        escape_next = False
                        continue
                    
                    if char == '\\' and in_string:
                        escape_next = True
                        continue
                    
                    if char == '"' and not escape_next:
                        in_string = not in_string
                        continue
                    
                    if not in_string:
                        if char == '{':
                            if brace_count == 0:
                                start_idx = i
                            brace_count += 1
                        elif char == '}':
                            brace_count -= 1
                            if brace_count == 0 and start_idx >= 0:
                                json_str = response_text[start_idx:i+1]
                                logger.info(f"✓ Found balanced JSON object ({len(json_str)} chars)")
                                try:
                                    result = json.loads(json_str)
                                    logger.info(f"✅ Successfully parsed JSON: {list(result.keys())}")
                                    return result
                                except json.JSONDecodeError as e:
                                    logger.warning(f"  Parse failed: {str(e)[:80]}")
                                    start_idx = -1
                
                # Method 4: Check for quota errors
                if "quota" in response_text.lower() or "exhausted" in response_text.lower():
                    raise HTTPException(status_code=429, detail="Gemini API quota exceeded. Please check https://ai.google.dev/rate-limit")
                
                # Log full response for debugging
                logger.error(f"❌ Could not extract JSON. Response preview:")
                logger.error(f"   Length: {len(response_text)} chars")
                logger.error(f"   First 300 chars: {response_text[:300]}")
                if len(response_text) > 300:
                    logger.error(f"   Last 200 chars: {response_text[-200:]}")
                
                raise HTTPException(status_code=502, detail="AI returned invalid JSON format. Please check API key and try again.")
            
            try:
                ai_result = extract_json_from_response(ai_result_text)
                logger.info(f"✅ JSON extraction successful: {list(ai_result.keys())}")
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"⚠️ JSON extraction error: {str(e)}")
                raise HTTPException(status_code=502, detail=f"JSON extraction failed: {str(e)}")

            ai_result = _normalize_analysis_result(ai_result)
            
            # Validate that all required fields are present
            required_fields = ["overview", "confidence", "phases", "instruments", "key_moments", "clinical_report", "patient_summary"]
            missing_fields = [f for f in required_fields if f not in ai_result or ai_result[f] is None]
            if missing_fields:
                logger.error(f"❌ AI response missing required fields: {missing_fields}")
                logger.error(f"   Available fields: {list(ai_result.keys())}")
                logger.error(f"   Full response: {json.dumps(ai_result, indent=2)[:500]}...")
                raise HTTPException(status_code=502, detail=f"AI response incomplete. Missing: {', '.join(missing_fields)}")
            
            # Scale timestamps to match actual video duration
            actual_duration = video_metadata.get("duration_seconds", 0)
            if actual_duration > 0:
                logger.info(f"📹 Scaling timestamps to actual video duration: {actual_duration}s")
                ai_result = _scale_timestamps(ai_result, actual_duration)
            
            # Validate against Pydantic model
            validated_analysis = AnalysisResponse(**ai_result)
            
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"AI analysis failed: {str(e)}")
            raise HTTPException(status_code=500, detail=f"AI analysis failed: {str(e)}")
        
        # Build patient summary text from validated analysis
        logger.info("Preparing patient summary...")
        patient_summary = (
            f"What happened: {validated_analysis.patient_summary.what_happened}\n\n"
            f"Recovery Timeline: {validated_analysis.patient_summary.recovery_timeline}"
        )
        
        # Generate PDF
        logger.info("Generating PDF report...")
        pdf_path = None
        try:
            pdf_path = create_pdf(json.dumps(ai_result, indent=2))
        except Exception as e:
            logger.warning(f"PDF generation failed: {str(e)}")
        
        # Build frame data for response
        frame_data = []
        for idx, frame_path in enumerate(extracted.get("frame_paths", [])):
            phase_idx = idx % len(validated_analysis.phases) if validated_analysis.phases else 0
            phase = validated_analysis.phases[phase_idx] if phase_idx < len(validated_analysis.phases) else None
            frame_url = f"/frames/{Path(frame_path).name}"
            timestamp = extracted["timestamps_seconds"][idx] if idx < len(extracted.get("timestamps_seconds", [])) else 0
            frame_data.append(FrameData(
                frame_url=frame_url,
                phase_index=phase_idx,
                timestamp=timestamp,
                phase_name=phase.phase_name if phase else None
            ))
        
        logger.info(f"📸 Built {len(frame_data)} frame data objects")
        if frame_data:
            logger.info(f"   First frame: timestamp={frame_data[0].timestamp}s")
            logger.info(f"   Last frame: timestamp={frame_data[-1].timestamp}s")
        
        logger.info("Analysis complete")
        
        return VideoAnalysisResult(
            ai_report=validated_analysis,
            patient_summary=patient_summary,
            frames=frame_data,
            pdf_path=pdf_path,
            video_filename=file.filename,  # Include video filename for player
            status="success"
        )
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Server error: {str(e)}")
    
    finally:
        # Cleanup temporary files
        for temp_file in temp_files:
            try:
                if isinstance(temp_file, str):
                    temp_file = Path(temp_file)
                if temp_file.exists():
                    temp_file.unlink()
                    logger.debug(f"Cleaned up: {temp_file}")
            except Exception as e:
                logger.warning(f"Failed to cleanup {temp_file}: {str(e)}")


@app.post("/video-sync/explain", response_model=TimestampExplanationResponse)
async def get_video_sync_explanation(request: VideoSyncRequest):
    """
    Get AI explanation for a specific timestamp in the analyzed video.
    Useful for users who want to understand what's happening at a particular moment.
    
    Request:
    - video_analysis: Complete analysis response from /analyze-video
    - timestamp: Timestamp in MM:SS format (e.g., "00:45")
    
    Returns:
    - Detailed explanation with medical significance
    - What's happening at that moment
    - What typically happens next
    """
    try:
        logger.info(f"Getting video sync explanation for timestamp: {request.timestamp}")
        
        # Validate timestamp format
        timestamp_parts = request.timestamp.split(":")
        if len(timestamp_parts) not in [2, 3]:
            raise HTTPException(
                status_code=400,
                detail="Timestamp must be in MM:SS or HH:MM:SS format"
            )
        
        # Initialize video sync analyzer
        analyzer = VideoSyncAnalyzer(request.video_analysis)
        
        # Get explanation for timestamp
        explanation = analyzer.get_explanation_for_timestamp(request.timestamp)
        
        logger.info(f"Generated explanation for {request.timestamp}")
        
        return explanation
        
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Video sync explanation failed: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate explanation: {str(e)}"
        )


@app.post("/video-sync/timeline")
async def get_video_sync_timeline(video_analysis: Dict):
    """
    Get timeline summary of key moments organized by surgical phases.
    Useful for creating an interactive video timeline UI.
    
    Returns:
    - Organized timeline by surgical phases
    - Key moments for user navigation
    """
    try:
        logger.info("Getting video timeline summary")
        
        # Initialize analyzer
        analyzer = VideoSyncAnalyzer(video_analysis)
        
        # Get timeline
        timeline = analyzer.get_timeline_summary()
        
        logger.info(f"Generated timeline with {len(timeline)} phases")
        
        return {
            "status": "success",
            "timeline": timeline,
            "phases": video_analysis.get("phases", []),
            "key_moments": video_analysis.get("key_moments", [])
        }
        
    except Exception as e:
        logger.error(f"Timeline generation failed: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate timeline: {str(e)}"
        )


# ============ STATIC FILES ============
# Serve specific directories for uploads and frames
app.mount("/frames", StaticFiles(directory=str(FRAMES_DIR_ABS)), name="frames")
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR_ABS)), name="uploads")


# ============ SERVE FRONTEND INDEX ============
@app.get("/")
async def root():
    """Serve frontend index.html"""
    frontend_path = Path(__file__).parent / "frontend" / "index.html"
    if frontend_path.exists():
        return FileResponse(str(frontend_path), media_type="text/html")
    return {"error": "index.html not found"}


@app.get("/test")
async def test_page():
    """Serve diagnostic test page"""
    test_path = Path(__file__).parent / "test_upload.html"
    if test_path.exists():
        return FileResponse(str(test_path), media_type="text/html")
    return {"error": "test_upload.html not found"}


# ============ SERVE STATIC FRONTEND FILES ============
# This must be LAST so API routes like /analyze-video have priority
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "frontend")), name="static")


def _get_available_port(preferred_port: int = 8000) -> int:
    """Return preferred port if available, otherwise find the next free port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", preferred_port))
            return preferred_port
        except OSError:
            # Find next available port
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("0.0.0.0", 0))  # OS assigns a free port
                free_port = s.getsockname()[1]
                logger.warning(f"Port {preferred_port} is busy. Using port {free_port} instead.")
                return free_port


if __name__ == "__main__":
    selected_port = _get_available_port(8000)
    logger.info(f"Starting server on port {selected_port}")
    uvicorn.run("main:app", host="0.0.0.0", port=selected_port, reload=False)