"""Private signed upload, server-side finalisation and short-lived downloads.
No attachment bytes traverse the Vercel browser request/response.
"""
import io, json, zipfile
from uuid import uuid4
from urllib.parse import quote, urlparse, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, func
from werkzeug.utils import secure_filename
from .extensions import db
from .models import TicketAttachment, TicketAuditLog
from .attachment_storage import _config, StorageError
from .services import change_service as svc, change_execution_service as execution

MAX_SIZE=10*1024*1024
TYPES={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.pdf':'application/pdf','.txt':'text/plain','.log':'text/plain',
       '.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
       '.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
STATES=('NEW','ASSESSMENT','APPROVED','SCHEDULED','ON_HOLD','IN_PROGRESS','REVIEW')

def _storage(method,endpoint,body=None,limit=MAX_SIZE+1):
    base,key,bucket=_config()
    req=Request(base+'/storage/v1/object/'+endpoint,method=method,data=body,
                headers={'apikey':key,'Authorization':'Bearer '+key,'Content-Type':'application/json','x-upsert':'false'})
    try:
        with urlopen(req,timeout=25) as resp: return resp.read(limit)
    except (HTTPError,URLError,TimeoutError) as exc: raise StorageError('Private storage request failed') from exc

def _path(path):
    _,_,bucket=_config()
    return quote(bucket,safe='')+'/'+quote(path,safe='/')

def sign_upload(path):
    base,_,_=_config()
    try:
        data=json.loads(_storage('POST','upload/sign/'+_path(path),b'{}',65536))
        token=data.get('token') or parse_qs(urlparse(data.get('url','')).query).get('token',[None])[0]
        if not isinstance(token,str) or not token: raise ValueError()
        return base+'/storage/v1/object/upload/sign/'+_path(path)+'?token='+quote(token,safe='')
    except (ValueError,KeyError,TypeError) as exc: raise StorageError('Invalid storage signing response') from exc

def sign_download(path,filename):
    base,_,_=_config()
    try:
        data=json.loads(_storage('POST','sign/'+_path(path),b'{"expiresIn":60}',65536))
        signed=data['signedURL']
        if not isinstance(signed,str) or not signed.startswith('/object/sign/'): raise ValueError()
        return base+'/storage/v1'+signed+('&' if '?' in signed else '?')+'download='+quote(filename,safe='')
    except (ValueError,KeyError,TypeError) as exc: raise StorageError('Invalid storage signing response') from exc

def fetch_uploaded(path):
    return _storage('GET','authenticated/'+_path(path))

def serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'],salt='unow-change-upload-v1')

def kind(t,actor):
    if actor.role not in ('ADMIN','AGENT'): return None
    if t.status=='REVIEW':
        if actor.id in execution.implementer_ids(t) and execution.unresolved(t): return 'evidence'
        return None
    if t.status in STATES and svc.editor(t,actor): return 'ordinary'
    return None

def active(t):
    return list(db.session.scalars(select(TicketAttachment).where(TicketAttachment.ticket_id==t.id,TicketAttachment.is_deleted.is_(False)).order_by(TicketAttachment.uploaded_at.desc())))

def attachment_kind(a):
    return 'evidence' if a.storage_path.startswith(f'changes/{a.ticket_id}/evidence/') else 'ordinary'

def cap(t,k):
    if sum(attachment_kind(a)==k for a in active(t))>=5: raise svc.ChangeError('Maximum five '+k+' attachments reached.')

def filename_type(value):
    if not isinstance(value,str): raise svc.ChangeError('Choose a file.')
    name=secure_filename(value)[:255]
    ext='.'+name.rsplit('.',1)[-1].lower() if '.' in name else ''
    if ext not in TYPES: raise svc.ChangeError('Allowed files: JPG, PNG, PDF, TXT, LOG, DOCX, XLSX.')
    return name,ext,TYPES[ext]

def validate_file(data,ext,size):
    if len(data)!=size or not 0<len(data)<=MAX_SIZE: raise svc.ChangeError('Uploaded file size is invalid.')
    valid=True
    if ext in ('.jpg','.jpeg'): valid=data.startswith(b'\xff\xd8\xff')
    elif ext=='.png': valid=data.startswith(b'\x89PNG\r\n\x1a\n')
    elif ext=='.pdf': valid=data.startswith(b'%PDF-')
    elif ext in ('.txt','.log'):
        try: data.decode('utf-8')
        except UnicodeError: valid=False
    else:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names=set(z.namelist())
                valid='[Content_Types].xml' in names and ('word/document.xml' if ext=='.docx' else 'xl/workbook.xml') in names and not any(n.lower().endswith('vbaproject.bin') for n in names)
        except (zipfile.BadZipFile,ValueError,RuntimeError): valid=False
    if not valid: raise svc.ChangeError('File content does not match its extension.')

def begin(ticket_id,data,actor):
    svc.allowed(data,{'expectedVersion','filename','sizeBytes'})
    t,d=svc.locked(ticket_id,data,actor,False,statuses=STATES)
    k=kind(t,actor)
    if not k: raise svc.ChangeError('Attachment addition not permitted.',403)
    cap(t,k)
    filename,ext,ctype=filename_type(data.get('filename'))
    size=data.get('sizeBytes')
    if type(size) is not int or not 0<size<=MAX_SIZE: raise svc.ChangeError('File must be between 1 byte and 10 MB.')
    path=f'changes/{t.id}/{k}/{uuid4().hex}/{filename}'
    try: url=sign_upload(path)
    except StorageError: raise svc.ChangeError('Private storage signing failed.',502)
    receipt=serializer().dumps(dict(ticket=str(t.id),actor=str(actor.id),version=t.version,kind=k,path=path,name=filename,ext=ext,ctype=ctype,size=size))
    return dict(uploadUrl=url,receipt=receipt,contentType=ctype)

def finalize(ticket_id,data,actor):
    svc.allowed(data,{'expectedVersion','receipt'})
    t,d=svc.locked(ticket_id,data,actor,False,statuses=STATES)
    try: r=serializer().loads(data.get('receipt',''),max_age=900)
    except (BadSignature,TypeError): raise svc.ChangeError('Upload receipt expired or invalid. Start again.')
    if r['ticket']!=str(t.id) or r['actor']!=str(actor.id) or r['version']!=t.version or kind(t,actor)!=r['kind']:
        raise svc.ChangeError('Upload no longer authorised. Refresh and start again.',409)
    if db.session.scalar(select(TicketAttachment.id).where(TicketAttachment.storage_path==r['path'])):
        raise svc.ChangeError('Upload already finalised.',409)
    cap(t,r['kind'])
    try: contents=fetch_uploaded(r['path'])
    except StorageError: raise svc.ChangeError('Uploaded object could not be verified. Retry finalisation or start again.',502)
    validate_file(contents,r['ext'],r['size'])
    a=TicketAttachment(ticket_id=t.id,storage_path=r['path'],original_filename=r['name'],content_type=r['ctype'],
        size_bytes=r['size'],uploaded_by=actor.id)
    db.session.add(a); db.session.flush()
    event(t,d,actor,a,'UPLOADED')
    return dict(id=str(a.id),version=t.version)

def lookup(t,attachment_id):
    a=db.session.get(TicketAttachment,attachment_id)
    if not a or a.ticket_id!=t.id or a.is_deleted: raise svc.ChangeError('Attachment not found.',404)
    return a

def event(t,d,actor,a,action):
    svc.touch(t,d)
    db.session.add(TicketAuditLog(ticket_id=t.id,actor_id=actor.id,action='CHANGE_ATTACHMENT_'+action,
        new_values={'attachmentId':str(a.id),'filename':a.original_filename,'kind':attachment_kind(a)}))
    svc.activity(t,actor,action.title()+' attachment: '+a.original_filename)

def remove(ticket_id,attachment_id,data,actor):
    svc.allowed(data,{'expectedVersion'})
    t,d=svc.locked(ticket_id,data,actor,False,statuses=STATES)
    a=lookup(t,attachment_id)
    if kind(t,actor)!='ordinary' or attachment_kind(a)!='ordinary': raise svc.ChangeError('Attachment removal not permitted.',403)
    a.is_deleted=True;a.deleted_by=actor.id;a.deleted_at=execution.now()
    event(t,d,actor,a,'REMOVED')

def context(t,actor):
    k=kind(t,actor)
    return dict(kind=k,rows=[dict(id=str(a.id),name=a.original_filename,size=a.size_bytes,kind=attachment_kind(a),
        uploadedBy=str(a.uploaded_by),uploadedAt=svc.iso(a.uploaded_at),removable=k=='ordinary' and attachment_kind(a)=='ordinary') for a in active(t)])
