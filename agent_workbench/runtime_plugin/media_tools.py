"""Local media tools. The optional wheel supplies FFmpeg without system changes."""
import json,math,shutil,subprocess


def ffmpeg_exe(preferred='ffmpeg'):
    found=shutil.which(preferred)
    if found:return found
    if preferred!='ffmpeg':raise FileNotFoundError(preferred)
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError,RuntimeError):raise RuntimeError('ffmpeg_not_installed') from None


def probe_file(path,preferred='ffprobe'):
    command=shutil.which(preferred)
    if command:
        raw=subprocess.check_output([command,'-v','error','-protocol_whitelist','file','-show_entries','format=duration:stream=width,height,codec_type','-of','json',str(path)],timeout=15,stderr=subprocess.DEVNULL)
        value=json.loads(raw);video=next((s for s in value.get('streams',[]) if s.get('codec_type')=='video'),{})
        result={'duration':float(value['format']['duration']),'width':video.get('width',0),'height':video.get('height',0)}
    else:
        from imageio_ffmpeg import read_frames
        reader=read_frames(str(path),input_params=['-threads','2'],output_params=['-threads','2'])
        try:metadata=next(reader)
        finally:reader.close()
        width,height=metadata.get('source_size',metadata.get('size',(0,0)))
        result={'duration':float(metadata['duration']),'width':width,'height':height}
    if not math.isfinite(result['duration']) or not .2<=result['duration']<=14400:raise ValueError('duration_limit')
    return result
