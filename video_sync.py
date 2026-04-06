"""
Video Synchronization Module - Provides timestamp-based AI explanations
Allows users to get detailed explanations for specific moments in the arthroscopy video
"""

import logging
from typing import Dict, List, Optional
from pydantic import BaseModel
import google.generativeai as genai
from Config import GEMINI_API_KEY, GEMINI_MODEL

logger = logging.getLogger(__name__)

# Initialize Gemini
genai.configure(api_key=GEMINI_API_KEY)
gemini_model = genai.GenerativeModel(GEMINI_MODEL)


class TimestampExplanation(BaseModel):
    """Model for timestamp-based explanation"""
    timestamp: str  # e.g., "00:45"
    seconds: float
    title: str
    explanation: str
    medical_significance: str
    next_action: Optional[str] = None


class VideoSyncAnalyzer:
    """
    Handles video synchronization and provides AI explanations for specific timestamps
    """

    def __init__(self, ai_analysis: dict):
        """
        Initialize with completed AI analysis from ARthroscopy video
        
        Args:
            ai_analysis: Complete AnalysisResponse dict from main analysis
        """
        self.ai_analysis = ai_analysis
        self.phases = ai_analysis.get("phases", [])
        self.key_moments = ai_analysis.get("key_moments", [])
        self.instruments = ai_analysis.get("instruments", [])
        self.clinical_report = ai_analysis.get("clinical_report", {})
        
    def get_explanation_for_timestamp(self, timestamp_str: str) -> TimestampExplanation:
        """
        Get detailed AI explanation for a specific timestamp
        
        Args:
            timestamp_str: Timestamp in format "MM:SS" or "HH:MM:SS"
            
        Returns:
            TimestampExplanation with detailed breakdown
        """
        # Convert timestamp to seconds
        time_parts = timestamp_str.split(":")
        if len(time_parts) == 2:
            minutes, seconds = map(int, time_parts)
            total_seconds = minutes * 60 + seconds
        elif len(time_parts) == 3:
            hours, minutes, seconds = map(int, time_parts)
            total_seconds = hours * 3600 + minutes * 60 + seconds
        else:
            raise ValueError(f"Invalid timestamp format: {timestamp_str}")
        
        logger.info(f"Getting explanation for timestamp: {timestamp_str} ({total_seconds}s)")
        
        # Find relevant phase
        phase_info = self._find_phase_at_timestamp(total_seconds)
        
        # Find relevant key moment
        key_moment_info = self._find_key_moment_at_timestamp(total_seconds)
        
        # Generate AI explanation
        explanation = self._generate_ai_explanation(
            timestamp_str,
            total_seconds,
            phase_info,
            key_moment_info
        )
        
        return explanation
    
    def _find_phase_at_timestamp(self, total_seconds: float) -> Optional[Dict]:
        """Find which surgical phase corresponds to this timestamp"""
        for phase in self.phases:
            # Parse phase timestamps
            start_parts = phase.get("start_timestamp", "00:00").split(":")
            end_parts = phase.get("end_timestamp", "00:00").split(":")
            
            start_seconds = self._parse_timestamp_to_seconds(start_parts)
            end_seconds = self._parse_timestamp_to_seconds(end_parts)
            
            if start_seconds <= total_seconds <= end_seconds:
                return phase
        
        return None
    
    def _find_key_moment_at_timestamp(self, total_seconds: float) -> Optional[Dict]:
        """Find if there's a key moment near this timestamp (within 5 seconds)"""
        for moment in self.key_moments:
            moment_parts = moment.get("timestamp", "00:00").split(":")
            moment_seconds = self._parse_timestamp_to_seconds(moment_parts)
            
            # Match if within 5 seconds
            if abs(moment_seconds - total_seconds) <= 5:
                return moment
        
        return None
    
    def _parse_timestamp_to_seconds(self, time_parts: List[str]) -> float:
        """Convert time parts to seconds"""
        if len(time_parts) == 2:
            minutes, seconds = map(int, time_parts)
            return minutes * 60 + seconds
        elif len(time_parts) == 3:
            hours, minutes, seconds = map(int, time_parts)
            return hours * 3600 + minutes * 60 + seconds
        else:
            return 0.0
    
    def _generate_ai_explanation(
        self, 
        timestamp_str: str, 
        total_seconds: float,
        phase_info: Optional[Dict],
        key_moment_info: Optional[Dict]
    ) -> TimestampExplanation:
        """Generate AI explanation using Groq for the current timestamp"""
        
        context = f"""
Based on the arthroscopy video analysis, explain what's happening at timestamp {timestamp_str}:

Current Phase: {phase_info.get('phase_name', 'Unknown') if phase_info else 'Unknown'}
Phase Description: {phase_info.get('description', '') if phase_info else ''}

Key Moment at this time: {key_moment_info.get('description', 'N/A') if key_moment_info else 'Regular observation'}

Instruments in use: {', '.join(self.instruments)}

Clinical Context:
- Findings: {self.clinical_report.get('findings', 'N/A')}
- Technique: {self.clinical_report.get('technique', 'N/A')}

Provide a detailed but concise explanation suitable for a patient or medical student. Include:
1. What is happening at this moment
2. Why this step is important
3. What the surgeon is looking for
4. Any potential risks or complications at this stage
5. What typically happens next

Format your response as JSON with these exact fields:
{
  "title": "Brief title of what's happening",
  "explanation": "Detailed explanation in simple language",
  "medical_significance": "Why this moment matters medically",
  "next_action": "What typically happens in the next 30 seconds"
}
"""
        
        try:
            logger.info(f"Requesting AI explanation from Gemini for timestamp {timestamp_str}")
            
            response = gemini_model.generate_content(
                context,
                generation_config=genai.types.GenerationConfig(
                    max_output_tokens=1000,
                    temperature=0.5
                )
            )
            
            response_text = response.text
            
            # Parse JSON response
            import json
            import re
            
            # Extract JSON from response
            json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
            if json_match:
                explanation_data = json.loads(json_match.group())
            else:
                explanation_data = {
                    "title": "Video Analysis",
                    "explanation": response_text,
                    "medical_significance": "Part of surgical procedure",
                    "next_action": "Continue observation"
                }
            
            return TimestampExplanation(
                timestamp=timestamp_str,
                seconds=total_seconds,
                title=explanation_data.get("title", "Analysis"),
                explanation=explanation_data.get("explanation", ""),
                medical_significance=explanation_data.get("medical_significance", ""),
                next_action=explanation_data.get("next_action")
            )
            
        except Exception as e:
            logger.error(f"Failed to generate AI explanation: {e}")
            # Return basic explanation without AI
            phase_name = phase_info.get("phase_name", "Procedure") if phase_info else "Procedure"
            return TimestampExplanation(
                timestamp=timestamp_str,
                seconds=total_seconds,
                title=phase_name,
                explanation=phase_info.get("description", "") if phase_info else "Analyzing video",
                medical_significance="Part of surgical assessment",
                next_action="Continue to next phase"
            )
    
    def get_timeline_summary(self) -> Dict[str, List[TimestampExplanation]]:
        """
        Get summary of all key timestamps in the video
        Returns organized by surgical phases
        """
        timeline = {}
        
        for phase in self.phases:
            phase_name = phase.get("phase_name", "Unknown")
            timeline[phase_name] = []
            
            # Get key moments for this phase
            for moment in self.key_moments:
                moment_ts = moment.get("timestamp", "00:00")
                # Simple check if moment is roughly in this phase
                timeline[phase_name].append({
                    "timestamp": moment_ts,
                    "description": moment.get("description", "")
                })
        
        return timeline
