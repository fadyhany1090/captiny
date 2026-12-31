"""URL configuration for the main OS GYM app."""

from django.urls import path
from . import views

urlpatterns = [
    # Main single-page application
    path('', views.home, name='home'),

    # Initial state bootstrap
    path('api/state/', views.api_state, name='api_state'),

    # Authentication
    path('api/auth/register/', views.api_register, name='api_register'),
    path('api/auth/login/', views.api_login, name='api_login'),
    path('api/auth/logout/', views.api_logout, name='api_logout'),

    # Owner access control
    path('api/owner/verify/', views.api_owner_verify, name='api_owner_verify'),
    path('api/owner/disable/', views.api_owner_disable, name='api_owner_disable'),

    # Tab 1: Coaches
    path('api/coaches/', views.api_coaches_list, name='api_coaches_list'),
    path('api/coaches/create/', views.api_coach_create, name='api_coach_create'),
    path('api/coaches/<int:coach_id>/update/', views.api_coach_update, name='api_coach_update'),
    path('api/coaches/<int:coach_id>/delete/', views.api_coach_delete, name='api_coach_delete'),

    # Tab 2: Pricing Poster
    path('api/pricing/', views.api_pricing_get, name='api_pricing_get'),
    path('api/pricing/update/', views.api_pricing_update, name='api_pricing_update'),

    # Tab 3: Private Workout Tracker
    path('api/workouts/', views.api_workouts_list, name='api_workouts_list'),
    path('api/workouts/create/', views.api_workout_create, name='api_workout_create'),
    path('api/workouts/<int:workout_id>/update/', views.api_workout_update, name='api_workout_update'),
    path('api/workouts/<int:workout_id>/delete/', views.api_workout_delete, name='api_workout_delete'),
]