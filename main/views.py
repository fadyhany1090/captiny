"""
Views and JSON API endpoints for OS GYM.

Routes include:
- home: Serves main/templates/index.html with CSRF cookie ensured.
- Auth APIs: register, login, logout (supports email OR username login).
- Owner Mode APIs: verify owner code / disable owner mode (staff/superusers
  automatically hold owner privileges).
- Coaches APIs: public listing (cached) + owner-only create/update/delete with image upload.
- Pricing APIs: public fetch (cached) + owner-only image upload, external URL, or reset.
- Workouts APIs: private per-user CRUD with automatic PR detection.
"""

from io import BytesIO
import json
import secrets
from datetime import date as dt_date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from PIL import Image, ImageOps
from django.conf import settings
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db.models import Max
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from .models import Coach, PricingPoster, UserProfile, WorkoutLog

# Maximum allowed image upload size (8 MB)
MAX_IMAGE_UPLOAD_BYTES = 8 * 1024 * 1024
# Maximum logical weight limit (matches DecimalField safety)
MAX_WEIGHT_KG = Decimal('1000')
# Maximum workouts returned per request to protect server & client performance
MAX_WORKOUTS_RETURNED = 100
ALLOWED_MUSCLES = {choice[0] for choice in WorkoutLog.MUSCLE_CHOICES}

# Cache keys & TTL (1 hour) to protect DB under heavy traffic
CACHE_KEY_COACHES = 'osgym_coaches_list'
CACHE_KEY_PRICING = 'osgym_pricing_poster'
PUBLIC_CACHE_TTL = 3600

# Default coaches inserted once when the database starts empty
SEED_COACHES = [
    {
        'name': 'كابتن كريم المنشاوي',
        'specialty': 'مدير التدريب وكمال الأجسام',
        'experience_years': 10,
        'schedule': 'السبت - الخميس | 4:00 م إلى 10:00 م',
        'bio': 'مدرب معتمد دولياً متخصص في بناء الكتلة العضلية وتجهيز اللاعبين للبطولات بخبرة تمتد لأكثر من 10 سنوات في تصميم البرامج التدريبية المتقدمة والتنشيف الاحترافي.',
        'certs': 'ISSA CPT, NASM PES, بطولة الجمهورية لكمال الأجسام',
        'photo_url': 'https://images.unsplash.com/photo-1567013127542-490d757e51fc?auto=format&fit=crop&w=800&q=80',
    },
    {
        'name': 'كابتن طارق عبد الرحمن',
        'specialty': 'مدرب القوة البدنية والأوزان الثقيلة',
        'experience_years': 8,
        'schedule': 'يومياً عدا الجمعة | 2:00 م إلى 9:00 م',
        'bio': 'خبير في تطوير الأداء الرياضي والرفع الثقيل (Powerlifting) مع تركيز خاص على تصحيح التكنيك وحماية المفاصل والوصول لأعلى أرقام قياسية بأمان.',
        'certs': 'NSCA CSCS, شهادة تدريب القوة Level 2, إسعافات أولية وإصابات ملاعب',
        'photo_url': 'https://images.unsplash.com/photo-1583454110551-21f2fa2afe61?auto=format&fit=crop&w=800&q=80',
    },
    {
        'name': 'كابتن مروان الشريف',
        'specialty': 'أخصائي تغذية رياضية وتأهيل بدني',
        'experience_years': 7,
        'schedule': 'الأحد - الخميس | 1:00 م إلى 8:00 م',
        'bio': 'متخصص في وضع خطط التغذية المخصصة للتضخيم وحرق الدهون، بالإضافة إلى برامج التأهيل الحركي بعد الإصابات الرياضية لتحسين جودة الحركة.',
        'certs': 'Precision Nutrition L1, دبلوم التغذية الرياضية المعتمدة, Rehab Specialist',
        'photo_url': 'https://images.unsplash.com/photo-1571019614242-c5c5dee9f50b?auto=format&fit=crop&w=800&q=80',
    },
    {
        'name': 'كابتن يوسف عادل',
        'specialty': 'مدرب لياقة بدنية وتخسيس وكروس ترينينج',
        'experience_years': 5,
        'schedule': 'يومياً عدا الاثنين | 5:00 م إلى 11:00 م',
        'bio': 'يساعدك على تحقيق أقصى حرق للدهون ورفع اللياقة القلبية والتحمل عبر حصص الكروس ترينينج والتمارين الوظيفية بأسلوب حماسي ومستمر.',
        'certs': 'ACE CPT, CrossFit Level 1, Functional Training',
        'photo_url': 'https://images.unsplash.com/photo-1594381898411-846e7d193883?auto=format&fit=crop&w=800&q=80',
    },
]


# =====================================================
# HELPER UTILITIES
# =====================================================

def _get_or_create_profile(user):
    """Return the UserProfile for a given user, creating it if missing."""
    profile, _ = UserProfile.objects.get_or_create(
        user=user,
        defaults={'full_name': user.first_name or user.username},
    )
    return profile


def _is_effective_owner(request):
    """Return True if the logged-in user currently has active owner privileges."""
    if not request.user.is_authenticated:
        return False
    # Allows staff/superusers to temporarily preview the regular member UI
    if request.session.get('force_member_view'):
        return False
    if request.user.is_superuser or request.user.is_staff:
        return True
    return _get_or_create_profile(request.user).is_owner


def _serialize_user(request):
    """Serialize current user state for the frontend."""
    if not request.user.is_authenticated:
        return None
    profile = _get_or_create_profile(request.user)
    display_name = profile.full_name or request.user.first_name or request.user.username
    return {
        'id': request.user.id,
        'username': request.user.username,
        'email': request.user.email,
        'name': display_name,
        'isOwner': _is_effective_owner(request),
        'isStaff': bool(request.user.is_staff or request.user.is_superuser),
    }


def _parse_json_body(request):
    """Safely parse a JSON request body; returns (dict, error_message)."""
    try:
        if not request.body:
            return {}, None
        data = json.loads(request.body.decode('utf-8'))
        if not isinstance(data, dict):
            return None, 'صيغة البيانات المرسلة غير صحيحة.'
        return data, None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, 'تعذر قراءة البيانات المرسلة (JSON غير صالح).'


def _is_valid_http_url(url):
    """Verify an external image URL starts with http:// or https:// and has a netloc."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
        return parsed.scheme in ('http', 'https') and bool(parsed.netloc)
    except ValueError:
        return False


def _validate_and_compress_image(uploaded_file, max_width=1000, quality=80):
    """Validate uploaded file, resize & compress to lightweight WebP, returning (file, error)."""
    if not uploaded_file:
        return None, None
    if uploaded_file.size > MAX_IMAGE_UPLOAD_BYTES:
        return None, 'حجم الصورة كبير جداً، الحد الأقصى 8 ميجابايت.'
    try:
        img = Image.open(uploaded_file)
        # Fix phone camera orientation (EXIF)
        img = ImageOps.exif_transpose(img)
        if img.mode in ('RGBA', 'P'):
            img = img.convert('RGB')

        # Resize down if wider than max_width
        if img.width > max_width:
            ratio = max_width / float(img.width)
            new_height = int(float(img.height) * ratio)
            img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

        buffer = BytesIO()
        img.save(buffer, format='WEBP', quality=quality, optimize=True)
        buffer.seek(0)

        base_name = uploaded_file.name.rsplit('.', 1)[0]
        compressed_file = ContentFile(buffer.read(), name=f"{base_name}.webp")
        return compressed_file, None
    except Exception:
        return None, 'الملف المرفوع ليس صورة صالحة.'


def _get_cached_coaches_and_pricing():
    """Return (coaches_list, pricing_dict) from cache; seed once only on cache miss."""
    coaches = cache.get(CACHE_KEY_COACHES)
    pricing = cache.get(CACHE_KEY_PRICING)

    if coaches is None or pricing is None:
        poster = PricingPoster.get_solo()
        if not poster.coaches_seeded:
            if not Coach.objects.exists():
                Coach.objects.bulk_create([Coach(**item) for item in SEED_COACHES])
            poster.coaches_seeded = True
            poster.save(update_fields=['coaches_seeded'])

        if coaches is None:
            coaches = [c.to_dict() for c in Coach.objects.all()]
            cache.set(CACHE_KEY_COACHES, coaches, PUBLIC_CACHE_TTL)

        if pricing is None:
            pricing = poster.to_dict()
            cache.set(CACHE_KEY_PRICING, pricing, PUBLIC_CACHE_TTL)

    return coaches, pricing


def _parse_positive_int(raw_val, default_val=1, minimum=1, field_label='القيمة'):
    """Convert raw input to an integer >= minimum."""
    try:
        val = int(str(raw_val).strip()) if raw_val is not None and str(raw_val).strip() != '' else default_val
        if val < minimum:
            return None, f'{field_label} يجب أن تكون {minimum} على الأقل.'
        return val, None
    except (ValueError, TypeError):
        return None, f'{field_label} غير صالحة.'


def _parse_weight(raw_val):
    """Convert raw input to a safe non-negative Decimal weight."""
    try:
        val = Decimal(str(raw_val).strip())
        if val < 0:
            return None, 'الوزن لا يمكن أن يكون بالسالب.'
        if val > MAX_WEIGHT_KG:
            return None, f'الوزن المدخل غير منطقي (الحد الأقصى {int(MAX_WEIGHT_KG)} كجم).'
        return val.quantize(Decimal('0.01')), None
    except (InvalidOperation, ValueError, TypeError):
        return None, 'قيمة الوزن غير صالحة.'


# =====================================================
# MAIN PAGE VIEW
# =====================================================

@ensure_csrf_cookie
def home(request):
    """Render the single-page OS GYM interface with a guaranteed CSRF cookie."""
    return render(request, 'index.html')


# =====================================================
# INITIAL BOOTSTRAP STATE
# =====================================================

@require_GET
def api_state(request):
    """Return initial user state, cached coaches/pricing poster, and recent user workouts."""
    coaches, pricing = _get_cached_coaches_and_pricing()
    workouts = []
    if request.user.is_authenticated:
        qs = WorkoutLog.objects.filter(user=request.user)[:MAX_WORKOUTS_RETURNED]
        workouts = [w.to_dict() for w in qs]
    return JsonResponse({
        'user': _serialize_user(request),
        'coaches': coaches,
        'pricing': pricing,
        'workouts': workouts,
        'csrfToken': get_token(request),
    })


# =====================================================
# AUTHENTICATION APIs
# =====================================================

@require_POST
def api_register(request):
    """Register a new gym member account and start an authenticated session."""
    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({'error': err}, status=400)

    name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''

    if not email or '@' not in email:
        return JsonResponse({'error': 'يرجى إدخال بريد إلكتروني صحيح.'}, status=400)
    if len(password) < 6:
        return JsonResponse({'error': 'كلمة المرور يجب أن تكون 6 أحرف على الأقل.'}, status=400)
    if User.objects.filter(email__iexact=email).exists() or User.objects.filter(username__iexact=email).exists():
        return JsonResponse({'error': 'هذا البريد الإلكتروني مسجل بالفعل.'}, status=400)

    display_name = (name or email.split('@')[0])[:150]
    try:
        user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            first_name=display_name,
        )
        profile = _get_or_create_profile(user)
        profile.full_name = display_name
        profile.save(update_fields=['full_name'])

        request.session.pop('force_member_view', None)
        auth_login(request, user)
        return JsonResponse({
            'user': _serialize_user(request),
            'workouts': [],
            'csrfToken': get_token(request),
        }, status=201)
    except Exception:
        return JsonResponse({'error': 'تعذر إنشاء الحساب حالياً، يرجى المحاولة مرة أخرى.'}, status=500)


@require_POST
def api_login(request):
    """Authenticate a member or admin using either email address or username."""
    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({'error': err}, status=400)

    identifier = (data.get('email') or data.get('username') or '').strip()
    password = data.get('password') or ''

    if not identifier or not password:
        return JsonResponse({'error': 'يرجى إدخال البريد الإلكتروني/اسم المستخدم وكلمة المرور.'}, status=400)

    # Allow logging in with email even if the underlying username differs (e.g. superuser)
    user_match = User.objects.filter(email__iexact=identifier).first()
    username_to_auth = user_match.username if user_match else identifier

    user = authenticate(request, username=username_to_auth, password=password)
    if user is None:
        return JsonResponse({'error': 'البريد الإلكتروني أو كلمة المرور غير صحيحة.'}, status=400)

    request.session.pop('force_member_view', None)
    auth_login(request, user)
    qs = WorkoutLog.objects.filter(user=user)[:MAX_WORKOUTS_RETURNED]
    workouts = [w.to_dict() for w in qs]
    return JsonResponse({
        'user': _serialize_user(request),
        'workouts': workouts,
        'csrfToken': get_token(request),
    })


@require_POST
def api_logout(request):
    """End the current user session and return a fresh CSRF token."""
    auth_logout(request)
    return JsonResponse({
        'ok': True,
        'csrfToken': get_token(request),
    })


# =====================================================
# OWNER ROLE APIs
# =====================================================

@require_POST
def api_owner_verify(request):
    """Activate gym owner mode after verifying OWNER_ACCESS_CODE (or staff status)."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'يرجى تسجيل الدخول بحسابك أولاً.'}, status=401)

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({'error': err}, status=400)

    entered_code = (data.get('code') or '').strip().upper()
    expected_code = str(getattr(settings, 'OWNER_ACCESS_CODE', '')).strip().upper()

    is_admin = request.user.is_superuser or request.user.is_staff
    if not is_admin:
        if not expected_code:
            return JsonResponse({'error': 'كود المالك غير مُعد في إعدادات السيرفر.'}, status=500)
        if not secrets.compare_digest(entered_code, expected_code):
            return JsonResponse({'error': 'كود المالك غير صحيح، يرجى المحاولة مرة أخرى.'}, status=403)

    profile = _get_or_create_profile(request.user)
    if not is_admin:
        profile.is_owner = True
        profile.save(update_fields=['is_owner'])
    request.session.pop('force_member_view', None)

    return JsonResponse({'user': _serialize_user(request)})


@require_POST
def api_owner_disable(request):
    """Return to regular member view."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'غير مصرح.'}, status=401)

    if request.user.is_superuser or request.user.is_staff:
        request.session['force_member_view'] = True
    else:
        profile = _get_or_create_profile(request.user)
        profile.is_owner = False
        profile.save(update_fields=['is_owner'])

    return JsonResponse({'user': _serialize_user(request)})


# =====================================================
# COACHES APIs (Tab 1)
# =====================================================

@require_GET
def api_coaches_list(request):
    """Public endpoint returning all coaches (cached)."""
    coaches, _ = _get_cached_coaches_and_pricing()
    return JsonResponse({'coaches': coaches})


@require_POST
def api_coach_create(request):
    """Owner-only endpoint to create a new coach with optional photo upload."""
    if not _is_effective_owner(request):
        return JsonResponse({'error': 'هذه العملية متاحة لمالك الجيم فقط.'}, status=403)

    name = (request.POST.get('name') or '').strip()[:150]
    specialty = (request.POST.get('specialty') or '').strip()[:200]
    bio = (request.POST.get('bio') or '').strip()
    schedule = ((request.POST.get('schedule') or '').strip() or 'متواجد يومياً بالصالة')[:200]
    certs = (request.POST.get('certs') or '').strip()
    photo_url = (request.POST.get('photo_url') or '').strip()[:500]
    uploaded_photo = request.FILES.get('photo')

    if not name or not specialty or not bio:
        return JsonResponse({'error': 'يرجى إدخال اسم الكابتن والتخصص والنبذة.'}, status=400)

    exp_years, exp_err = _parse_positive_int(
        request.POST.get('experience_years'),
        default_val=1,
        minimum=1,
        field_label='سنوات الخبرة',
    )
    if exp_err:
        return JsonResponse({'error': exp_err}, status=400)

    if uploaded_photo:
        uploaded_photo, img_err = _validate_and_compress_image(uploaded_photo, max_width=800)
        if img_err:
            return JsonResponse({'error': img_err}, status=400)
        photo_url = ''
    elif photo_url and not _is_valid_http_url(photo_url):
        return JsonResponse({'error': 'رابط الصورة غير صالح، يجب أن يبدأ بـ http:// أو https://'}, status=400)

    try:
        coach = Coach.objects.create(
            name=name,
            specialty=specialty,
            experience_years=exp_years,
            schedule=schedule,
            bio=bio,
            certs=certs,
            photo=uploaded_photo or None,
            photo_url=photo_url,
        )
        # Mark seeded so future deletions aren't overwritten
        poster = PricingPoster.get_solo()
        if not poster.coaches_seeded:
            poster.coaches_seeded = True
            poster.save(update_fields=['coaches_seeded'])
        cache.delete(CACHE_KEY_COACHES)
        return JsonResponse({'coach': coach.to_dict()}, status=201)
    except Exception:
        return JsonResponse({'error': 'تعذر إضافة الكابتن حالياً.'}, status=500)


@require_POST
def api_coach_update(request, coach_id):
    """Owner-only endpoint to update an existing coach."""
    if not _is_effective_owner(request):
        return JsonResponse({'error': 'هذه العملية متاحة لمالك الجيم فقط.'}, status=403)

    coach = Coach.objects.filter(pk=coach_id).first()
    if not coach:
        return JsonResponse({'error': 'لم يتم العثور على الكابتن المطلوب.'}, status=404)

    name = (request.POST.get('name') or '').strip()[:150]
    specialty = (request.POST.get('specialty') or '').strip()[:200]
    bio = (request.POST.get('bio') or '').strip()
    schedule = ((request.POST.get('schedule') or '').strip() or 'متواجد يومياً بالصالة')[:200]
    certs = (request.POST.get('certs') or '').strip()
    photo_url = (request.POST.get('photo_url') or '').strip()[:500]
    uploaded_photo = request.FILES.get('photo')

    if not name or not specialty or not bio:
        return JsonResponse({'error': 'يرجى إدخال اسم الكابتن والتخصص والنبذة.'}, status=400)

    exp_years, exp_err = _parse_positive_int(
        request.POST.get('experience_years'),
        default_val=coach.experience_years,
        minimum=1,
        field_label='سنوات الخبرة',
    )
    if exp_err:
        return JsonResponse({'error': exp_err}, status=400)

    if uploaded_photo:
        uploaded_photo, img_err = _validate_and_compress_image(uploaded_photo, max_width=800)
        if img_err:
            return JsonResponse({'error': img_err}, status=400)
        if coach.photo:
            coach.photo.delete(save=False)
        coach.photo = uploaded_photo
        coach.photo_url = ''
    elif photo_url:
        if not _is_valid_http_url(photo_url):
            return JsonResponse({'error': 'رابط الصورة غير صالح، يجب أن يبدأ بـ http:// أو https://'}, status=400)
        if coach.photo:
            coach.photo.delete(save=False)
            coach.photo = None
        coach.photo_url = photo_url

    coach.name = name
    coach.specialty = specialty
    coach.experience_years = exp_years
    coach.schedule = schedule
    coach.bio = bio
    coach.certs = certs
    coach.save()
    cache.delete(CACHE_KEY_COACHES)

    return JsonResponse({'coach': coach.to_dict()})


@require_POST
def api_coach_delete(request, coach_id):
    """Owner-only endpoint to delete a coach and its uploaded image file."""
    if not _is_effective_owner(request):
        return JsonResponse({'error': 'هذه العملية متاحة لمالك الجيم فقط.'}, status=403)

    coach = Coach.objects.filter(pk=coach_id).first()
    if not coach:
        return JsonResponse({'error': 'لم يتم العثور على الكابتن المطلوب.'}, status=404)

    if coach.photo:
        coach.photo.delete(save=False)
    coach.delete()
    cache.delete(CACHE_KEY_COACHES)
    return JsonResponse({'ok': True, 'deletedId': coach_id})


# =====================================================
# PRICING POSTER APIs (Tab 2)
# =====================================================

@require_GET
def api_pricing_get(request):
    """Public endpoint returning the active subscription pricing image metadata (cached)."""
    _, pricing = _get_cached_coaches_and_pricing()
    return JsonResponse({'pricing': pricing})


@require_POST
def api_pricing_update(request):
    """Owner-only endpoint to replace the pricing poster image, URL, caption, or restore default."""
    if not _is_effective_owner(request):
        return JsonResponse({'error': 'هذه الميزة متاحة لمالك الجيم فقط.'}, status=403)

    poster = PricingPoster.get_solo()
    restore_default = request.POST.get('restore_default') == '1'
    caption = (request.POST.get('caption') or '').strip()[:400]
    image_url = (request.POST.get('image_url') or '').strip()[:500]
    uploaded_image = request.FILES.get('image')

    profile = _get_or_create_profile(request.user)
    actor_name = (profile.full_name or request.user.first_name or request.user.username)[:150]

    if restore_default:
        if poster.image:
            poster.image.delete(save=False)
            poster.image = None
        poster.image_url = ''
        poster.caption = PricingPoster.DEFAULT_CAPTION
        poster.updated_at = timezone.now()
        poster.updated_by = actor_name
        poster.save()
        cache.delete(CACHE_KEY_PRICING)
        return JsonResponse({'pricing': poster.to_dict()})

    if uploaded_image:
        uploaded_image, img_err = _validate_and_compress_image(uploaded_image, max_width=1200)
        if img_err:
            return JsonResponse({'error': img_err}, status=400)
        if poster.image:
            poster.image.delete(save=False)
        poster.image = uploaded_image
        poster.image_url = ''
    elif image_url:
        if not _is_valid_http_url(image_url):
            return JsonResponse({'error': 'رابط الصورة غير صالح، يجب أن يبدأ بـ http:// أو https://'}, status=400)
        if poster.image:
            poster.image.delete(save=False)
            poster.image = None
        poster.image_url = image_url

    poster.caption = caption or PricingPoster.DEFAULT_CAPTION
    poster.updated_at = timezone.now()
    poster.updated_by = actor_name
    poster.save()
    cache.delete(CACHE_KEY_PRICING)

    return JsonResponse({'pricing': poster.to_dict()})


# =====================================================
# PRIVATE WORKOUT TRACKER APIs (Tab 3)
# =====================================================

@require_GET
def api_workouts_list(request):
    """Return recent workout logs belonging strictly to the currently logged-in user."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'يرجى تسجيل الدخول أولاً.'}, status=401)
    qs = WorkoutLog.objects.filter(user=request.user)[:MAX_WORKOUTS_RETURNED]
    workouts = [w.to_dict() for w in qs]
    return JsonResponse({'workouts': workouts})


@require_POST
def api_workout_create(request):
    """Create a workout entry for the current user and detect if it sets a new PR."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'يرجى تسجيل الدخول أولاً.'}, status=401)

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({'error': err}, status=400)

    exercise = (data.get('exercise') or '').strip()[:200]
    muscle = (data.get('muscle') or 'صدر').strip()
    notes = (data.get('notes') or '').strip()[:500]
    date_str = (data.get('date') or '').strip()

    if not exercise:
        return JsonResponse({'error': 'يرجى إدخال اسم التمرين.'}, status=400)
    if muscle not in ALLOWED_MUSCLES:
        muscle = 'أخرى'

    try:
        workout_date = dt_date.fromisoformat(date_str)
    except ValueError:
        return JsonResponse({'error': 'صيغة التاريخ غير صحيحة.'}, status=400)

    weight, w_err = _parse_weight(data.get('weight', 0))
    if w_err:
        return JsonResponse({'error': w_err}, status=400)

    reps, r_err = _parse_positive_int(data.get('reps'), default_val=1, minimum=1, field_label='العدات')
    if r_err:
        return JsonResponse({'error': r_err}, status=400)

    sets, s_err = _parse_positive_int(data.get('sets'), default_val=1, minimum=1, field_label='المجموعات')
    if s_err:
        return JsonResponse({'error': s_err}, status=400)

    # Check user's previous max weight for this exact exercise before saving
    old_max = (
        WorkoutLog.objects.filter(user=request.user, exercise__iexact=exercise)
        .aggregate(max_w=Max('weight'))['max_w']
    )
    is_new_pr = bool(old_max is not None and old_max > 0 and weight > old_max)

    log = WorkoutLog.objects.create(
        user=request.user,
        date=workout_date,
        muscle=muscle,
        exercise=exercise,
        weight=weight,
        reps=reps,
        sets=sets,
        notes=notes,
    )
    return JsonResponse({'workout': log.to_dict(), 'isNewPr': is_new_pr}, status=201)


@require_POST
def api_workout_update(request, workout_id):
    """Update a workout entry owned by the current user."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'يرجى تسجيل الدخول أولاً.'}, status=401)

    log = WorkoutLog.objects.filter(pk=workout_id, user=request.user).first()
    if not log:
        return JsonResponse({'error': 'لم يتم العثور على السجل المطلوب.'}, status=404)

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({'error': err}, status=400)

    exercise = (data.get('exercise') or '').strip()[:200]
    muscle = (data.get('muscle') or log.muscle).strip()
    notes = (data.get('notes') or '').strip()[:500]
    date_str = (data.get('date') or '').strip()

    if not exercise:
        return JsonResponse({'error': 'يرجى إدخال اسم التمرين.'}, status=400)
    if muscle not in ALLOWED_MUSCLES:
        muscle = 'أخرى'

    try:
        workout_date = dt_date.fromisoformat(date_str)
    except ValueError:
        return JsonResponse({'error': 'صيغة التاريخ غير صحيحة.'}, status=400)

    weight, w_err = _parse_weight(data.get('weight', log.weight))
    if w_err:
        return JsonResponse({'error': w_err}, status=400)

    reps, r_err = _parse_positive_int(data.get('reps'), default_val=log.reps, minimum=1, field_label='العدات')
    if r_err:
        return JsonResponse({'error': r_err}, status=400)

    sets, s_err = _parse_positive_int(data.get('sets'), default_val=log.sets, minimum=1, field_label='المجموعات')
    if s_err:
        return JsonResponse({'error': s_err}, status=400)

    log.date = workout_date
    log.muscle = muscle
    log.exercise = exercise
    log.weight = weight
    log.reps = reps
    log.sets = sets
    log.notes = notes
    log.save()

    return JsonResponse({'workout': log.to_dict()})


@require_POST
def api_workout_delete(request, workout_id):
    """Delete a workout entry owned by the current user."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'يرجى تسجيل الدخول أولاً.'}, status=401)

    log = WorkoutLog.objects.filter(pk=workout_id, user=request.user).first()
    if not log:
        return JsonResponse({'error': 'لم يتم العثور على السجل المطلوب.'}, status=404)

    log.delete()
    return JsonResponse({'ok': True, 'deletedId': workout_id})
