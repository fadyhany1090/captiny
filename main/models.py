"""
Database models for the OS GYM Django application.

Models:
- UserProfile: Extends Django's built-in User with full name and owner flag.
- Coach: Stores gym coaches, photos, bio, experience, schedule, and certificates.
- PricingPoster: Singleton storing the active subscription pricing image & caption.
- WorkoutLog: Stores each authenticated player's private weight/reps/sets records.
"""

from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver


class UserProfile(models.Model):
    """Profile linked one-to-one with Django's built-in User model."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile',
        verbose_name='المستخدم',
    )
    full_name = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='الاسم الكامل',
    )
    is_owner = models.BooleanField(
        default=False,
        verbose_name='صلاحية مالك الجيم',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الإنشاء')

    class Meta:
        verbose_name = 'ملف عضو'
        verbose_name_plural = 'ملفات الأعضاء'

    def __str__(self):
        return self.full_name or self.user.username


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """Automatically create a UserProfile whenever a new User is registered."""
    if created:
        UserProfile.objects.get_or_create(
            user=instance,
            defaults={'full_name': instance.first_name or instance.username},
        )


class Coach(models.Model):
    """Represents a certified gym coach displayed in Tab 1."""

    name = models.CharField(max_length=150, verbose_name='اسم الكابتن')
    specialty = models.CharField(max_length=200, verbose_name='التخصص')
    experience_years = models.PositiveIntegerField(default=1, verbose_name='سنوات الخبرة')
    schedule = models.CharField(
        max_length=200,
        blank=True,
        default='متواجد يومياً بالصالة',
        verbose_name='مواعيد التواجد',
    )
    bio = models.TextField(verbose_name='نبذة عن الكابتن')
    certs = models.TextField(
        blank=True,
        help_text='افصل بين كل شهادة والأخرى بفاصلة ,',
        verbose_name='الشهادات والاعتمادات',
    )
    photo = models.ImageField(
        upload_to='coaches/',
        blank=True,
        null=True,
        verbose_name='صورة مرفوعة',
    )
    photo_url = models.URLField(
        max_length=500,
        blank=True,
        verbose_name='رابط صورة خارجي',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاريخ الإضافة')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخر تعديل')

    class Meta:
        ordering = ['id']
        verbose_name = 'كابتن'
        verbose_name_plural = 'الكباتن'

    def __str__(self):
        return f'{self.name} — {self.specialty}'

    def get_photo_url(self):
        """Return uploaded media photo URL if available, else the external URL."""
        if self.photo:
            try:
                return self.photo.url
            except ValueError:
                pass
        return self.photo_url or ''

    def get_certs_list(self):
        """Split comma-separated certificates string into a clean list."""
        if not self.certs:
            return []
        return [item.strip() for item in self.certs.split(',') if item.strip()]

    def to_dict(self):
        """Serialize coach instance to JSON-friendly dictionary for the frontend."""
        return {
            'id': self.id,
            'name': self.name,
            'specialty': self.specialty,
            'experienceYears': self.experience_years,
            'schedule': self.schedule or 'متواجد يومياً بالصالة',
            'bio': self.bio,
            'certs': self.get_certs_list(),
            'photoUrl': self.get_photo_url(),
            'externalPhotoUrl': self.photo_url or '',
            'createdAt': self.created_at.isoformat() if self.created_at else None,
        }


class PricingPoster(models.Model):
    """
    Singleton model storing the active subscription pricing image shown in Tab 2.
    Using pk=1 guarantees there is always a single active pricing poster record.
    """

    DEFAULT_CAPTION = 'الأسعار شاملة استخدام جميع الأجهزة، الكارديو، والخزائن اليومية.'

    image = models.ImageField(
        upload_to='pricing/',
        blank=True,
        null=True,
        verbose_name='صورة الأسعار المرفوعة',
    )
    image_url = models.URLField(
        max_length=500,
        blank=True,
        verbose_name='رابط صورة خارجي',
    )
    caption = models.CharField(
        max_length=400,
        default=DEFAULT_CAPTION,
        verbose_name='ملاحظة / عنوان العرض',
    )
    updated_by = models.CharField(
        max_length=150,
        blank=True,
        default='إدارة الجيم',
        verbose_name='تم التحديث بواسطة',
    )
    updated_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاريخ آخر تحديث',
    )
    coaches_seeded = models.BooleanField(
        default=False,
        verbose_name='تمت إضافة الكباتن الافتراضيين',
    )

    class Meta:
        verbose_name = 'صورة أسعار الاشتراكات'
        verbose_name_plural = 'صورة أسعار الاشتراكات'

    def __str__(self):
        return f'بوستر الأسعار (آخر تحديث: {self.updated_at or "التصميم الافتراضي"})'

    @classmethod
    def get_solo(cls):
        """Fetch or create the singleton PricingPoster record (pk=1)."""
        obj, _ = cls.objects.get_or_create(
            pk=1,
            defaults={'caption': cls.DEFAULT_CAPTION},
        )
        return obj

    def get_image_url(self):
        """Return uploaded pricing poster URL, external URL, or empty string for default canvas."""
        if self.image:
            try:
                return self.image.url
            except ValueError:
                pass
        return self.image_url or ''

    def to_dict(self):
        """Serialize pricing poster state to JSON for the frontend."""
        return {
            'imageData': self.get_image_url(),
            'caption': self.caption or self.DEFAULT_CAPTION,
            'updatedAt': self.updated_at.isoformat() if self.updated_at else None,
            'updatedBy': self.updated_by or 'إدارة الجيم',
        }


class WorkoutLog(models.Model):
    """Stores an individual workout entry private to a specific member."""

    MUSCLE_CHOICES = [
        ('صدر', 'صدر'),
        ('ظهر', 'ظهر'),
        ('أرجل', 'أرجل'),
        ('أكتاف', 'أكتاف'),
        ('ذراع', 'ذراع'),
        ('بطن', 'بطن'),
        ('أخرى', 'أخرى'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='workout_logs',
        verbose_name='اللاعب',
    )
    date = models.DateField(verbose_name='التاريخ')
    muscle = models.CharField(
        max_length=50,
        choices=MUSCLE_CHOICES,
        default='صدر',
        verbose_name='العضلة / اليوم',
    )
    exercise = models.CharField(max_length=200, verbose_name='اسم التمرين')
    weight = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=0,
        verbose_name='الوزن (كجم)',
    )
    reps = models.PositiveIntegerField(default=1, verbose_name='العدات')
    sets = models.PositiveIntegerField(default=1, verbose_name='المجموعات')
    notes = models.CharField(max_length=500, blank=True, verbose_name='ملاحظات')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='وقت التسجيل')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخر تعديل')

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = 'سجل تمرين'
        verbose_name_plural = 'سجلات التمارين'
        indexes = [
            models.Index(fields=['user', '-date', '-created_at']),
            models.Index(fields=['user', 'exercise']),
        ]

    def __str__(self):
        return f'{self.user.username} | {self.exercise} ({self.weight}kg × {self.reps} × {self.sets})'

    def to_dict(self):
        """Serialize workout entry to JSON-friendly dictionary for the frontend."""
        weight_val = float(self.weight)
        # Convert whole floats (e.g., 60.0) cleanly to int (60) for display
        if weight_val.is_integer():
            weight_val = int(weight_val)
        return {
            'id': self.id,
            'date': self.date.isoformat() if self.date else '',
            'muscle': self.muscle,
            'exercise': self.exercise,
            'weight': weight_val,
            'reps': self.reps,
            'sets': self.sets,
            'notes': self.notes or '',
            'createdAt': self.created_at.isoformat() if self.created_at else '',
        }
