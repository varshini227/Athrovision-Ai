from Config import GEMINI_API_KEY, GEMINI_MODEL
import json
import logging
import time
from typing import Optional
import google.generativeai as genai
from pathlib import Path
import base64

logger = logging.getLogger(__name__)

# Initialize Gemini models (using google-generativeai)
genai.configure(api_key=GEMINI_API_KEY)
gemini_vision_model = genai.GenerativeModel(GEMINI_MODEL)
gemini_text_model = genai.GenerativeModel(GEMINI_MODEL)

class AIProcessor:

    def _call_gemini_with_retry(self, prompt: str, max_tokens: int = 2000, max_retries: int = 5) -> Optional[str]:
        """
        Make API call to Gemini LLM with exponential backoff retry logic
        Handles rate limits, quota exhaustion, and transient errors
        """
        for attempt in range(max_retries):
            try:
                logger.info(f"Gemini API call attempt {attempt + 1}/{max_retries}")
                response = gemini_text_model.generate_content(
                    prompt,
                    generation_config=genai.types.GenerationConfig(
                        max_output_tokens=max_tokens,
                        temperature=0.4
                    )
                )
                
                if response and response.text:
                    # Check if response looks like valid output (contains JSON or structured data)
                    response_text = response.text.strip()
                    if response_text and not response_text.startswith("Error") and not response_text.startswith("I cannot"):
                        logger.info("Gemini API call successful")
                        return response_text
                    else:
                        logger.warning(f"Gemini returned error/refusal: {response_text[:100]}")
                        return None
                else:
                    logger.warning("Empty response from Gemini API")
                    return None
                    
            except Exception as e:
                error_msg = str(e)
                logger.error(f"Gemini API error (attempt {attempt + 1}): {error_msg[:200]}")
                
                # Handle rate limit (429) with exponential backoff
                if "429" in error_msg or "RESOURCE_EXHAUSTED" in error_msg or "quota" in error_msg.lower():
                    if attempt < max_retries - 1:
                        wait_time = (2 ** attempt) + 1
                        logger.warning(f"Rate limited/Quota exceeded. Waiting {wait_time}s before retry...")
                        time.sleep(wait_time)
                        continue
                    else:
                        logger.error("Max retries exceeded - Gemini quota exhausted. Check https://ai.google.dev/rate-limit")
                        return None
                
                # Handle authentication errors (return immediately)
                if "401" in error_msg or "Unauthorized" in error_msg or "authentication" in error_msg.lower():
                    logger.error(f"Authentication failed - invalid Gemini API key: {e}")
                    return None
                
                # Other errors - retry with backoff
                else:
                    if attempt < max_retries - 1:
                        wait_time = (2 ** attempt)
                        logger.warning(f"API error, retrying in {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                    else:
                        logger.error(f"Max retries exceeded after {max_retries} attempts")
                        return None
        
        return None

    def describe_frames_with_gemini(self, frame_paths: list) -> str:
        """
        Use Gemini 2.0 Flash vision model to analyze and describe video frames in detail
        Returns a comprehensive text description of surgical observations
        """
        try:
            if not frame_paths:
                logger.warning("No frame paths provided to Gemini vision analysis")
                return ""
            
            logger.info(f"Starting Gemini vision analysis of {len(frame_paths)} frames...")
            
            # Prepare frame images for Gemini
            images = []
            for frame_path in frame_paths[:5]:  # Gemini can handle multiple images - use up to 5 key frames
                try:
                    path = Path(frame_path)
                    if path.exists():
                        with open(frame_path, 'rb') as f:
                            image_data = base64.standard_b64encode(f.read()).decode('utf-8')
                            images.append({
                                'mime_type': 'image/jpeg',
                                'data': image_data
                            })
                            logger.info(f"✓ Loaded frame: {path.name}")
                except Exception as e:
                    logger.warning(f"Could not load frame {frame_path}: {e}")
                    continue
            
            if not images:
                logger.warning("No valid frames could be loaded for Gemini analysis")
                return ""
            
            # Create prompt for Gemini vision analysis
            vision_prompt = f"""You are an expert orthopedic surgeon analyzing arthroscopy video frames with precision.

EXHAUSTIVE FRAME ANALYSIS - BE SPECIFIC AND DETAILED:

1. PROCEDURE TYPE: 
   - Exact procedure name (ACL recon, meniscus repair, loose body removal, cartilage treatment, etc.)
   - Patient positioning
   - Portal locations visible

2. SURGICAL INSTRUMENTS - LIST EVERY TOOL VISIBLE:
   Identify EACH instrument by name and when it appears:
   - Arthroscope (30°, 70°, etc. if visible)
   - Shavers (size, speed, settings if visible)
   - Probes, elevators, graspers (specific types)
   - Drills, reamers, guides
   - Cannulas, retractors
   - Suture passers, knot-tying devices
   - Fixation (screws, anchors, buttons - what type?)
   - Any specialized equipment

3. SURGICAL PHASES - IDENTIFY EXACT PHASES:
   For each distinct phase visible, describe:
   - Phase name and purpose
   - Instruments used
   - Specific actions performed
   - Anatomical structures being worked on
   - Estimated duration if determinable

4. KEY SURGICAL MOMENTS - IDENTIFY CRITICAL EVENTS:
   For each important surgical event, document:
   - EXACT timestamp or frame indicator
   - Type of event (diagnosis, technical milestone, complication avoidance, critical step)
   - Clinical significance
   - What was accomplished or observed
   - Any findings (tear, damage, pathology confirmation, etc.)
   Examples: "Port establishment", "ACL tear confirmed", "Graft preparation begins", "Screw fixation", "Final Lachman test"

5. PATHOLOGY FINDINGS:
   - Specific injuries or pathologies observed
   - Severity assessment
   - Associated findings
   - Tissue quality observed

6. TECHNICAL QUALITY ASSESSMENT:
   - Video quality (1-10): Clarity of visualization
   - Lighting adequacy
   - Instrument interference or shadowing
   - Tissue visualization completeness
   - Estimated confidence: 20-95% (based on visibility and ability to interpret)

RESPOND WITH HIGHLY SPECIFIC OBSERVATIONS. Every claim must be based on what is visible in frames.
If uncertain, state "possibly" or "appears to be" rather than asserting."""

            # Call Gemini vision model
            logger.info("Sending frames to Gemini 2.0 Flash for vision analysis...")
            try:
                # Build content with images for Gemini (google-generativeai format)
                # The API accepts text and PIL Images directly
                from PIL import Image
                import io
                
                content_parts = [vision_prompt]
                for img in images:
                    try:
                        # Decode base64 image
                        img_data = base64.b64decode(img['data'])
                        pil_image = Image.open(io.BytesIO(img_data))
                        content_parts.append(pil_image)
                        logger.debug("✓ Image added to content")
                    except Exception as img_err:
                        logger.warning(f"Could not add image: {img_err}")
                        continue
                
                if len(content_parts) < 2:
                    logger.warning("No valid images loaded. Falling back to text-only analysis.")
                    return ""
                
                response = gemini_vision_model.generate_content(content_parts)
                
                if response and response.text:
                    visual_description = response.text
                    logger.info("Gemini vision analysis successful")
                    logger.debug(f"Vision description preview: {visual_description[:500]}...")
                    return visual_description
                else:
                    logger.warning("Empty response from Gemini vision model")
                    return ""
            except Exception as gemini_error:
                logger.error(f"Gemini API error: {gemini_error}")
                return ""
                
        except Exception as e:
            logger.error(f"Gemini vision analysis failed: {e}")
            return ""

    def analyze_frames(self, frame_paths, video_metadata=None):
        """
        Two-step analysis: 
        STEP 1: Use Gemini vision model to describe what's actually in the frames
        STEP 2: Use Groq to structure that description into surgical report
        """
        num_frames = len(frame_paths)
        
        # STEP 1: Get visual description from Gemini
        logger.info("=" * 70)
        logger.info("STEP 1: GEMINI VISION ANALYSIS")
        logger.info("=" * 70)
        
        visual_description = self.describe_frames_with_gemini(frame_paths)
        
        if not visual_description:
            logger.warning("Gemini analysis returned empty description. Using video metadata only.")
            visual_description = f"Video metadata: {num_frames} frames extracted. Duration: {video_metadata.get('duration_seconds', 'unknown')} seconds."
        
        # Extract duration from metadata for phase count
        duration_seconds = 0
        if video_metadata and isinstance(video_metadata, dict):
            duration_seconds = video_metadata.get('duration_seconds', 0)
        
        # Determine number of phases based on video duration
        if duration_seconds < 300:
            num_phases = 3
            phase_guidance = "3 surgical phases"
        elif duration_seconds < 900:
            num_phases = 5
            phase_guidance = "5 surgical phases"
        else:
            num_phases = 7
            phase_guidance = "7 surgical phases"
        
        # STEP 2: Send Gemini's visual description to Groq for structured analysis
        logger.info("=" * 70)
        logger.info("STEP 2: GEMINI STRUCTURED ANALYSIS")
        logger.info("=" * 70)
        
        prompt = f"""You are an expert Orthopedic Surgeon creating a comprehensive surgical analysis report.

VISUAL OBSERVATIONS FROM DETAILED VIDEO ANALYSIS:
{visual_description}

---

CRITICAL: You MUST return VALID JSON ONLY. No markdown, no extra text. PURE JSON.

TASK: Generate a COMPLETE surgical analysis report based on ONLY the observations above.

REQUIRED JSON STRUCTURE:
{{
  "overview": "2-3 sentence summary of THIS SPECIFIC procedure based on observations",
  "confidence": <REQUIRED: integer 50-95 ONLY - NEVER null, NEVER text>,
  "phases": [
    {{
      "phase_name": "<specific phase name>",
      "start_timestamp": "MM:SS",
      "end_timestamp": "MM:SS",
      "description": "<specific technical details from observations>"
    }}
  ],
  "instruments": [
    "Instrument 1 from observations",
    "Instrument 2 from observations",
    "Instrument 3 from observations"
  ],
  "key_moments": [
    {{
      "timestamp": "MM:SS",
      "description": "<specific surgical event with clinical significance>"
    }}
  ],
  "clinical_report": {{
    "findings": "<specific pathology and findings FROM observations>",
    "technique": "<specific surgical technique details FROM observations>"
  }},
  "patient_summary": {{
    "What happened": "<patient-friendly explanation OF THIS SPECIFIC procedure>",
    "Recovery Timeline": "<recovery timeline specific to procedure type>"
  }}
}}

MINIMUM REQUIREMENTS:
- Overview: Required, 2-3 sentences specific to observations
- Confidence: Required, integer 50-95 (NEVER null or text)
- Phases: {num_phases} phases with descriptions from observations
- Instruments: MINIMUM 5 instruments from observations
- Key moments: MINIMUM 4 specific surgical events with timestamps
- Clinical report: findings and technique from observations only
- Patient summary: What happened and Recovery Timeline fields

CRITICAL RULES:
1. ALL data MUST come from observations provided - NO template data
2. confidence MUST be integer 50-95, NEVER null, NEVER text
3. Each timestamp MUST be in MM:SS format
4. RETURN ONLY VALID JSON - no markdown, no text outside JSON
5. Use valid JSON syntax - proper quotes, commas, brackets
6. No incomplete objects or truncated responses

CONFIDENCE SCORING:
- 85-95: Crystal clear visualization of all structures
- 75-84: Good visibility with minor limitations
- 65-74: Adequate visibility with some technical issues
- 50-64: Poor visibility but interpretable

EXTRACTION GUIDELINES:
- Extract EVERY instrument mentioned: arthroscope, shavers, probes, graspers, drills, screws, etc.
- Extract EVERY surgical milestone: diagnosis, preparation, tunnel creation, fixation, testing, etc.
- Map observations to realistic time progression
- Ensure key_moments are specific events with clinical significance

RESPOND WITH ONLY VALID JSON. NO EXPLANATION. NO MARKDOWN. NO XML. NO HTML. ONLY JSON."""

        logger.info("Starting comprehensive frame analysis with Gemini API...")
        response = self._call_gemini_with_retry(prompt, max_tokens=4000, max_retries=5)
        
        if not response:
            raise Exception("Failed to analyze frames after multiple retries. Check your Gemini API key.")
        
        return response

    def patient_summary(self, doctor_report):
        """Generate patient summary from clinical report"""
        prompt = f"""Explain this medical report in simple, patient-friendly words:

{doctor_report}"""
        
        logger.info("Generating patient summary...")
        response = self._call_gemini_with_retry(prompt, max_tokens=500, max_retries=3)
        
        if not response:
            raise Exception("Failed to generate patient summary.")
        
        return response
