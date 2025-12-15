import os
import yaml
import smtplib
import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from twilio.rest import Client
from api_service.app.services.zone_monitoring_service import get_alert_threshold
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

_config = None

def _load_config():
    global _config
    if _config is not None:
        return _config
    
    from api_service.app.utils.path_utils import get_api_service_dir
    
    api_service_dir = get_api_service_dir()
    config_path = os.path.join(api_service_dir, "config", "alerts.yaml")
    config = {}
    
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
        except Exception as e:
            logger.error(f"_load_config - Error loading alerts config file: {e}")
            config = {}
    
    _config = {
        'smtp': {
            'server': os.getenv('SMTP_SERVER', config.get('smtp', {}).get('server', '')),
            'port': int(os.getenv('SMTP_PORT', config.get('smtp', {}).get('port', 587))),
            'username': os.getenv('SMTP_USERNAME', config.get('smtp', {}).get('username', '')),
            'password': os.getenv('SMTP_PASSWORD', config.get('smtp', {}).get('password', '')),
            'from_address': os.getenv('SMTP_FROM_ADDRESS', config.get('smtp', {}).get('from_address', '')),
            'to_address': os.getenv('SMTP_TO_ADDRESS', config.get('smtp', {}).get('to_address', ''))
        },
        'twilio_whatsapp': {
            'account_sid': os.getenv('TWILIO_WHATSAPP_ACCOUNT_SID', config.get('twilio_whatsapp', {}).get('account_sid', '')),
            'auth_token': os.getenv('TWILIO_WHATSAPP_AUTH_TOKEN', config.get('twilio_whatsapp', {}).get('auth_token', '')),
            'from_number': os.getenv('TWILIO_WHATSAPP_FROM_NUMBER', config.get('twilio_whatsapp', {}).get('from_number', '')),
            'to_number': os.getenv('TWILIO_WHATSAPP_TO_NUMBER', config.get('twilio_whatsapp', {}).get('to_number', ''))
        },
        'twilio_sms': {
            'account_sid': os.getenv('TWILIO_SMS_ACCOUNT_SID', config.get('twilio_sms', {}).get('account_sid', '')),
            'auth_token': os.getenv('TWILIO_SMS_AUTH_TOKEN', config.get('twilio_sms', {}).get('auth_token', '')),
            'from_number': os.getenv('TWILIO_SMS_FROM_NUMBER', config.get('twilio_sms', {}).get('from_number', '')),
            'to_number': os.getenv('TWILIO_SMS_TO_NUMBER', config.get('twilio_sms', {}).get('to_number', ''))
        },
        'alerts': {
            'attach_face_image': os.getenv('ALERT_ATTACH_FACE_IMAGE', config.get('alerts', {}).get('attach_face_image', False)) in [True, 'true', 'True', '1', 1],
            'blocked_person_threshold': float(os.getenv('BLOCKED_PERSON_THRESHOLD', config.get('alerts', {}).get('blocked_person_threshold', 0.0))),
            'cooldown_times': config.get('alerts', {}).get('cooldown_times', {
                'blocked_person': 30,
                'camera_obstruction': 300,
                'zone_people_count': 120,
                'zone_violation': 30
            })
        }
    }
    
    return _config

def _send_email(subject: str, body: str, config: dict, attachments: list = None, html_body: str = None):
    smtp_config = config['smtp']
    if not smtp_config['server'] or not smtp_config['from_address'] or not smtp_config['to_address']:
        logger.warning(f"_send_email - Email not sent: SMTP configuration incomplete")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = smtp_config['from_address']
        msg['To'] = smtp_config['to_address']
        msg['Subject'] = subject
        
        if html_body:
            msg.attach(MIMEText(body, 'plain'))
            msg.attach(MIMEText(html_body, 'html'))
        else:
            msg.attach(MIMEText(body, 'plain'))
        
        if attachments:
            for attachment in attachments:
                if isinstance(attachment, str):
                    if os.path.exists(attachment):
                        with open(attachment, 'rb') as f:
                            img_data = f.read()
                        img = MIMEImage(img_data)
                        img.add_header('Content-Disposition', 'attachment', filename=os.path.basename(attachment))
                        msg.attach(img)
                    elif attachment.startswith('http://') or attachment.startswith('https://'):
                        pass # team yet to done
                elif isinstance(attachment, bytes):
                    img = MIMEImage(attachment)
                    img.add_header('Content-Disposition', 'attachment', filename='image.jpg')
                    msg.attach(img)
        
        server = smtplib.SMTP(smtp_config['server'], smtp_config['port'])
        server.starttls()
        if smtp_config['username'] and smtp_config['password']:
            server.login(smtp_config['username'], smtp_config['password'])
        server.send_message(msg)
        server.quit()
        logger.debug(f"_send_email - Email sent successfully: {subject}")
        return True
    except Exception as e:
        logger.error(f"_send_email - Error sending email: {e}")
        return False

def _send_whatsapp(message_text: str, config: dict, media_url: str = None):
    whatsapp_config = config['twilio_whatsapp']
    if not whatsapp_config['account_sid'] or not whatsapp_config['auth_token'] or not whatsapp_config['from_number'] or not whatsapp_config['to_number']:
        logger.warning(f"_send_whatsapp - WhatsApp not sent: Twilio WhatsApp configuration incomplete")
        return False
    
    try:
        client = Client(whatsapp_config['account_sid'], whatsapp_config['auth_token'])
        
        if media_url:
            message = client.messages.create(
                body=message_text,
                from_=f"whatsapp:{whatsapp_config['from_number']}",
                to=f"whatsapp:{whatsapp_config['to_number']}",
                media_url=[media_url]
            )
        else:
            message = client.messages.create(
                body=message_text,
                from_=f"whatsapp:{whatsapp_config['from_number']}",
                to=f"whatsapp:{whatsapp_config['to_number']}"
            )
        logger.debug(f"_send_whatsapp - WhatsApp message sent successfully")
        return True
    except Exception as e:
        logger.error(f"_send_whatsapp - Error sending WhatsApp message: {e}")
        return False

def _send_sms(message_text: str, config: dict):

    sms_config = config['twilio_sms']
    
    if not sms_config['account_sid'] or not sms_config['auth_token'] or not sms_config['from_number'] or not sms_config['to_number']:
        logger.warning(f"_send_sms - SMS not sent: Twilio SMS configuration incomplete")
        return None
    
    try:
        account_sid = sms_config['account_sid']
        auth_token = sms_config['auth_token']
        from_number = sms_config['from_number']
        to_number = sms_config['to_number']

        client = Client(account_sid, auth_token)
        message = client.messages.create(
            from_=from_number,
            body=message_text,
            to=to_number
        )
        
        logger.debug(f"_send_sms - SMS sent successfully: {message.sid}")
        return message.sid
        
    except Exception as e:
        logger.error(f"_send_sms - Error sending SMS: {e}", exc_info=True)
        return None

def _generate_alert_message(alert_type: str, event: dict) -> dict:
  
    name = event.get('recognized_name', 'Unknown')
    face_id = event.get('face_id', 'Unknown')
    camera_id = event.get('camera_id', 'N/A')
    timestamp = event.get('timestamp', 'N/A')
    video_file_path = event.get('video_file_path')
    track_id = event.get('track_id', face_id)
    
    import os
    video_link_text = ""
    video_link_html = ""
    if video_file_path:
        # video_file_path is now relative (e.g., "incident_videos/2025-11-12/video.mp4")
        # Construct URL for static file serving
        base_url = os.getenv('VIDEO_BASE_URL', 'http://localhost:8000')
        if video_file_path.startswith('incident_videos/'):
            # Already in correct format
            video_url = f"{base_url.rstrip('/')}/{video_file_path}"
        else:
            # Handle legacy absolute paths or construct from relative
            video_url = f"{base_url.rstrip('/')}/incident_videos/{video_file_path}" if not os.path.isabs(video_file_path) else video_file_path
        
        video_link_text = f"\n\nVideo Footage: {video_url}"
        video_link_html = f'<br><br><strong>Video Footage:</strong> <a href="{video_url}">Click here to view incident video</a>'
    else:
        video_link_text = "\n\nVideo Footage: Recording in progress, will be available shortly..."
        video_link_html = '<br><br><strong>Video Footage:</strong> Recording in progress, will be available shortly...'
    
    alert_templates = {
        'blocked_person': {
            'subject': 'Blocked Person Detected',
            'body': f"Blocked person ID {face_id}, name: {name} walking in the premises.\nCamera: {camera_id}\nTimestamp: {timestamp}{video_link_text}",
            'sms_body': f"Blocked person ID {face_id}, name: {name} walking in the premises. Camera: {camera_id}",
            'whatsapp_body': f"Blocked Person Detected\n\nPerson ID: {face_id}\nName: {name}\nCamera: {camera_id}\nTime: {timestamp}{video_link_text}"
        },
        'camera_obstruction': {
            'subject': 'Camera Obstruction Detected',
            'body': f"Camera obstruction detected!\n\nCamera ID: {camera_id}\nLocation: {event.get('camera_location', 'Unknown')}\nObstruction Score: {event.get('obstruction_score', 0.0):.2f}\nTimestamp: {timestamp}{video_link_text}" + (f"\nError: {event.get('error_message')}" if event.get('error_message') else ""),
            'sms_body': f"Camera obstruction detected! Camera: {camera_id} ({event.get('camera_location', 'Unknown')}). Score: {event.get('obstruction_score', 0.0):.2f}",
            'whatsapp_body': f"Camera Obstruction Detected\n\nCamera ID: {camera_id}\nLocation: {event.get('camera_location', 'Unknown')}\nObstruction Score: {event.get('obstruction_score', 0.0):.2f}\nTime: {timestamp}{video_link_text}" + (f"\n\nError: {event.get('error_message')}" if event.get('error_message') else "")
        },
        'zone_violation': {
            'subject': 'Zone Violation Alert',
            'body': f"Person (Track ID: {track_id}) stayed inside restricted zone for more than {get_alert_threshold()} seconds.\nCamera: {camera_id}\nTimestamp: {timestamp}{video_link_text}",
            'sms_body': f"Zone violation! Person (Track ID: {track_id}) stayed in restricted zone >{get_alert_threshold()}s. Camera: {camera_id}",
            'whatsapp_body': f"Zone Violation Alert\n\nPerson Track ID: {track_id}\nCamera: {camera_id}\nTime: {timestamp}{video_link_text}"
        },
        'zone_people_count': {
            'subject': 'Crowd forming in the zone',
            'body': f"Zone '{event.get('zone_name', 'Unknown')}' has {event.get('people_count', 0)} people (threshold exceeded).\nCamera: {camera_id}\nTimestamp: {timestamp}{video_link_text}",
            'sms_body': f"Zone alert! {event.get('zone_name', 'Zone')} has {event.get('people_count', 0)} people. Camera: {camera_id}",
            'whatsapp_body': f"Crowd forming in the zone\n\nZone: {event.get('zone_name', 'Unknown')}\nPeople Count: {event.get('people_count', 0)}\nCamera: {camera_id}\nTime: {timestamp}{video_link_text}"
        },
    }
    
    template = alert_templates.get(alert_type, {
        'subject': f'Alert: {alert_type}',
        'body': f"Alert type: {alert_type}\nPerson ID: {face_id}\nName: {name}\nCamera: {camera_id}\nTimestamp: {timestamp}{video_link_text}",
        'sms_body': f"Alert: {alert_type} - {name} (ID: {face_id}) at {camera_id}",
        'whatsapp_body': f"Alert: {alert_type}\n\nPerson: {name}\nID: {face_id}\nCamera: {camera_id}\nTime: {timestamp}{video_link_text}"
    })
    
    email_body_html = template['body'].replace('\n', '<br>')
    if video_link_html:
        email_body_html += video_link_html
    
    return {
        'subject': template['subject'],
        'email_body': template['body'],
        'email_body_html': email_body_html,
        'sms_body': template['sms_body'],
        'whatsapp_body': template['whatsapp_body'],
        'media_url': event.get('cropped_face_url') if event.get('cropped_face_url') else None
    }

def send_alert(event: dict, alert_type: str = None, channels: list = None):
   
    if not alert_type:
        alert_type = event.get('alert_type') or event.get('event_type', 'blocked_person')
    
    if channels is None:
        channels = ['email', 'sms', 'whatsapp']
    
    config = _load_config()
    message_content = _generate_alert_message(alert_type, event)
    
    results = {
        'email': False,
        'sms': None,
        'whatsapp': False
    }
    
    if 'email' in channels:
        attachments = []
        if config['alerts']['attach_face_image'] and event.get('cropped_face'):
            attachments.append(event.get('cropped_face'))
        results['email'] = _send_email(
            subject=message_content['subject'],
            body=message_content['email_body'],
            config=config,
            attachments=attachments,
            html_body=message_content.get('email_body_html')
        )
    
    if 'sms' in channels:
        results['sms'] = _send_sms(
            message_text=message_content['sms_body'],
            config=config
        )
    
    if 'whatsapp' in channels:
        results['whatsapp'] = _send_whatsapp(
            message_text=message_content['whatsapp_body'],
            config=config,
            media_url=message_content.get('media_url')
        )
    
    return results


