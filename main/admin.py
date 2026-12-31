from django.contrib import admin

# Register your models here.
"""
Django Admin configuration for OS GYM.
Allows the gym owner to also manage coaches, replace the pricing image,
view member profiles, and inspect workout logs directly from /admin/.
"""

from django.contrib import admin
from django.utils.html import format_html

from .models import Coach, PricingPoster, UserProfile, WorkoutLog


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'full_name', 'is_owner', 'created_at')
    list_filter = ('is_owner', 'created_at')
    search_fields = ('user__username', 'user__email', 'full_name')
    list_editable = ('is_owner',)


@admin.register(Coach)
class CoachAdmin(admin.ModelAdmin):
    list_display = ('preview_thumb', 'name', 'specialty', 'experience_years', 'schedule')
    search_fields = ('name', 'specialty', 'bio', 'certs')
    list_filter = ('experience_years',)

    def preview_thumb(self, obj):
        """Display a small circular thumbnail preview of the coach photo."""
        url = obj.get_photo_url()
        if url:
            return format_html(
                '<img src="{}" style="width:44px;height:44px;border-radius:10px;object-fit:cover;" />',
                url,
            )
        return '—'

    preview_thumb.short_description = 'الصورة'


@admin.register(PricingPoster)
class PricingPosterAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'preview_poster', 'updated_by', 'updated_at', 'coaches_seeded')

    def has_add_permission(self, request):
        """Restrict PricingPoster to a single active record."""
        return not PricingPoster.objects.exists()

    def preview_poster(self, obj):
        """Display a thumbnail of the active subscription pricing image."""
        url = obj.get_image_url()
        if url:
            return format_html(
                '<img src="{}" style="max-height:70px;border-radius:8px;border:1px solid #333;" />',
                url,
            )
        return 'التصميم الافتراضي'

    preview_poster.short_description = 'المعاينة'


@admin.register(WorkoutLog)
class WorkoutLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'date', 'muscle', 'exercise', 'weight', 'reps', 'sets')
    list_filter = ('muscle', 'date', 'user')
    search_fields = ('user__username', 'user__email', 'exercise', 'notes')
    date_hierarchy = 'date'