import cv2
from pathlib import Path
from Config import FRAMES_TO_EXTRACT
from typing import Dict, List, Tuple

class VideoProcessor:

    def get_video_metadata(self, video_path: str) -> Dict:
        """Extract video metadata including FPS, duration, and total frames"""
        cap = cv2.VideoCapture(str(video_path))
        
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        
        # Calculate duration correctly
        duration_seconds = total_frames / fps if fps > 0 else 0
        
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        
        cap.release()
        
        return {
            "total_frames": total_frames,
            "fps": fps,
            "duration_seconds": duration_seconds,
            "width": width,
            "height": height
        }

    def frame_number_to_timecode(self, frame_number: int, fps: float) -> str:
        """Convert frame number to timecode format HH:MM:SS"""
        if fps <= 0:
            return "00:00:00"
        
        total_seconds = int(frame_number / fps)
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60
        
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def frame_number_to_timestamp(self, frame_number: int, fps: float) -> float:
        """Convert frame number to timestamp in seconds"""
        if fps <= 0:
            return 0.0
        return frame_number / fps

    def extract_frames(self, video_path, output_dir=None):
        """Extract evenly distributed frames from video with timestamp synchronization"""
        cap = cv2.VideoCapture(str(video_path))

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)

        step = max(total_frames // FRAMES_TO_EXTRACT, 1)

        frames = []
        frame_numbers = []
        timecodes = []
        timestamps_seconds = []

        if output_dir is None:
            output_dir = Path(video_path).parent
        else:
            output_dir = Path(output_dir)
        
        output_dir.mkdir(exist_ok=True)

        for i in range(FRAMES_TO_EXTRACT):
            frame_no = i * step

            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)

            success, frame = cap.read()

            if success:
                img_path = output_dir / f"frame_{i}_{Path(video_path).stem}.jpg"

                cv2.imwrite(str(img_path), frame)

                frames.append(str(img_path))
                frame_numbers.append(frame_no)
                
                # Convert frame number to timestamps
                timestamp_seconds = self.frame_number_to_timestamp(frame_no, fps)
                timestamps_seconds.append(timestamp_seconds)
                timecodes.append(self.frame_number_to_timecode(frame_no, fps))

        cap.release()

        return {
            "frame_paths": frames,
            "frame_numbers": frame_numbers,
            "timestamps_seconds": timestamps_seconds,
            "timecodes": timecodes,
            "fps": fps,
            "total_frames": total_frames,
            "duration_seconds": total_frames / fps if fps > 0 else 0
        }

    def extract_key_frame(self, video_path, frame_number, output_path):
        """Extract a specific frame from video and save to output path"""
        cap = cv2.VideoCapture(str(video_path))
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_number)
        success, image = cap.read()
        if success:
            Path(output_path).parent.mkdir(exist_ok=True, parents=True)
            cv2.imwrite(str(output_path), image)
            cap.release()
            return str(output_path)
        cap.release()
        return None