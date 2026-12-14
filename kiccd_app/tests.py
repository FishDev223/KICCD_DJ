from unittest.mock import patch
from datetime import date, time
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.contrib.auth import get_user_model
from django.urls import resolve, reverse

from .forms import SampleSiteForm
from .models import Basin, County, Fisher, IcEvent, Pool, Project, SampleSite, SiteType, State, Trib


class IcEventEffortCalculationTests(SimpleTestCase):
	def test_effort_calculation_and_existing_values(self):
		cases = (
			(time(9, 15), time(10, 0), None, Decimal('45.00')),
			(time(9, 15), time(9, 16, 30), None, Decimal('1.50')),
			(time(0, 0), time(0, 1), None, Decimal('1.00')),
			(time(9, 15), None, None, 0),
			(time(9, 15), time(10, 0), Decimal('12.00'), Decimal('12.00')),
		)
		for start, end, effort, expected in cases:
			with self.subTest(start=start, end=end, effort=effort):
				event = IcEvent(
					event_date=date(2026, 1, 1),
					site=SampleSite(latitude=0, longitude=0),
					start_time=start,
					end_time=end,
					effort_min=effort,
				)
				with patch('kiccd_app.models.Dates.objects.get') as get_date, \
						patch('django.db.models.Model.save'):
					get_date.return_value = None
					event.save()
				self.assertEqual(event.effort_min, expected)


class CatchListPermissionTests(SimpleTestCase):
	def test_view_permission_controls_access(self):
		cases = (
			('ichp_harvest_list', 'kiccd_app.view_ichpcatch'),
			('subsample_data', 'kiccd_app.view_subsample'),
		)
		for route, permission in cases:
			for granted in (True, False):
				with self.subTest(route=route, granted=granted):
					url = reverse(f'kiccd_app:{route}')
					request = RequestFactory().get(url)
					request.user = get_user_model()(username='test-user')
					request.user.has_perms = lambda perms: granted and set(perms) == {permission}
					with patch('django.views.generic.list.ListView.get', return_value=HttpResponse()):
						if granted:
							self.assertEqual(resolve(url).func(request).status_code, 200)
						else:
							with self.assertRaises(PermissionDenied):
								resolve(url).func(request)


class LoginViewTests(TestCase):
	def test_invalid_credentials_reopen_the_login_modal(self):
		response = self.client.post(
			reverse('kiccd_app:login'),
			{'username': 'incorrect-user', 'password': 'incorrect-password'},
		)

		self.assertEqual(response.status_code, 400)
		self.assertTemplateUsed(response, 'kiccd_app/index.html')
		self.assertTrue(response.context['login_modal_open'])
		self.assertContains(response, 'Please enter a correct username and password.', status_code=400)
		self.assertContains(response, 'value="incorrect-user"', status_code=400)


class FisherCreatePermissionTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(
			username='view-only-user',
			password='test-password',
		)
		self.client.force_login(self.user)

	def test_user_without_add_permission_can_view_disabled_form(self):
		response = self.client.get(reverse('kiccd_app:fisher_create'))

		self.assertEqual(response.status_code, 200)
		self.assertFalse(response.context['can_add_fisher'])
		self.assertContains(response, 'This form is view-only.')
		self.assertContains(response, '<fieldset disabled', html=False)
		self.assertNotContains(response, 'type="submit"')

	def test_user_without_add_permission_cannot_submit_fisher(self):
		response = self.client.post(
			reverse('kiccd_app:fisher_create'),
			{'first_name': 'Ada', 'last_name': 'Lovelace'},
		)

		self.assertEqual(response.status_code, 403)
		self.assertEqual(Fisher.objects.count(), 0)


class SampleSiteProjectAssociationTests(TestCase):
	def test_sample_site_form_saves_multiple_projects(self):
		pool = Pool.objects.create(pool_id=1, name='Test Pool')
		basin = Basin.objects.create(name='Test Basin', abbrev='TB')
		state = State.objects.create(state_id=1, name='Test State', abbrev='TS')
		county = County.objects.create(state=state, name='Test County')
		trib = Trib.objects.create(basin=basin, pool=pool, name='Test Tributary')
		site_type = SiteType.objects.create(name='River', abbrev='RIV')
		projects = [
			Project.objects.create(project_id=101, name='Project One'),
			Project.objects.create(project_id=102, name='Project Two'),
		]

		form = SampleSiteForm({
			'name': 'Test Site',
			'type': site_type.pk,
			'pool': pool.pk,
			'state': state.pk,
			'county': county.pk,
			'basin': basin.pk,
			'trib': trib.pk,
			'woody_debris': 'on',
			'submersed_av': 'on',
			'projects': [project.pk for project in projects],
		})

		self.assertTrue(form.is_valid(), form.errors)
		sample_site = form.save()

		self.assertQuerySetEqual(
			sample_site.projects.order_by('project_id'),
			projects,
		)


class SampleSitesGeoJSONProjectFilterTests(TestCase):
	def setUp(self):
		self.user = get_user_model().objects.create_user(
			username='site-lookup-user',
			password='test-password',
		)
		self.client.force_login(self.user)
		self.projects = [
			Project.objects.create(project_id=201, name='Lookup Project One'),
			Project.objects.create(project_id=202, name='Lookup Project Two'),
		]
		pool = Pool.objects.create(pool_id=2, name='Lookup Pool')
		basin = Basin.objects.create(name='Lookup Basin', abbrev='LB')
		state = State.objects.create(state_id=2, name='Lookup State', abbrev='LS')
		county = County.objects.create(state=state, name='Lookup County')
		trib = Trib.objects.create(basin=basin, pool=pool, name='Lookup Tributary')
		site_type = SiteType.objects.create(name='Lookup River', abbrev='LR')
		self.sites = []
		for index, name in enumerate(('Shared Lookup Site', 'Project Two Lookup Site'), start=1):
			site = SampleSite.objects.create(
				name=name,
				latitude=40 + index,
				longitude=-80 - index,
				type=site_type,
				pool=pool,
				state=state,
				county=county,
				woody_debris=False,
				submersed_av=False,
				basin=basin,
				trib=trib,
			)
			self.sites.append(site)
		self.sites[0].projects.add(*self.projects)
		self.sites[1].projects.add(self.projects[1])

	def test_geojson_can_be_filtered_to_sites_associated_with_a_project(self):
		response = self.client.get(
			reverse('kiccd_app:api_sample_sites_geojson'),
			{'project_id': self.projects[0].pk},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			[feature['properties']['id'] for feature in response.json()['features']],
			[self.sites[0].pk],
		)

	def test_geojson_without_project_filter_keeps_existing_behavior(self):
		response = self.client.get(reverse('kiccd_app:api_sample_sites_geojson'))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.json()['features']), len(self.sites))

	def test_site_lookup_returns_all_sites_associated_with_project(self):
		response = self.client.get(
			reverse('kiccd_app:api_sample_sites_lookup'),
			{'project_id': self.projects[0].pk},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			[site['id'] for site in response.json()['results']],
			[self.sites[0].pk],
		)
