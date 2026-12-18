from unittest.mock import MagicMock, call, patch
import csv
from datetime import date, time
from decimal import Decimal
from io import StringIO
import sqlite3
from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.template.loader import render_to_string
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.urls import resolve, reverse

from .forms import SampleSiteForm
from .models import Basin, County, Crew, Fisher, FishSex, FishSpecies, Gear, IcCatch, IcEvent, Partner, Pool, Project, SampleSite, SiteType, State, Trib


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


class IcEventCardCpueTests(SimpleTestCase):
	def test_species_cpue_and_unavailable_effort(self):
		efforts = (Decimal('7'), Decimal('30'), Decimal('0'), Decimal('-1'), None)
		events = [
			SimpleNamespace(event_id=i, effort_min=effort, crew_lead=SimpleNamespace(leader=''))
			for i, effort in enumerate(efforts, 1)
		]
		rows = [
			{'event_id': event_id, 'species__name': name, 'total_count': count,
			 'mean_length': None, 'mean_weight': None}
			for event_id, name, count in (
				(1, 'Silver Carp', 3), (1, 'Bighead Carp', 0),
				(2, 'Grass Carp', 5), (2, 'Unknown Count', None),
				(3, 'Zero Effort', 2), (4, 'Negative Effort', 2),
				(5, 'Missing Effort', 2),
			)
		]
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'))
		request.user = get_user_model()(username='test-user')
		with patch('kiccd_app.views.IcEvent.objects') as event_objects, \
				patch('kiccd_app.views.IcCatch.objects') as catch_objects, \
				patch('kiccd_app.views.render', return_value=HttpResponse()) as render:
			queryset = event_objects.all.return_value.select_related.return_value
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catch_objects.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value = rows
			resolve(request.path).func(request)

		context = render.call_args.args[2]
		self.assertEqual([row['cpue'] for row in events[0].species_summary],
						 [Decimal(180) / 7, Decimal(0)])
		self.assertEqual([row['cpue'] for row in events[1].species_summary],
						 [Decimal(10), None])
		for event in events[2:]:
			self.assertIsNone(event.species_summary[0]['cpue'])

		html = render_to_string('kiccd_app/pages/ic-event-cards.html', context, request=request)
		self.assertIn('CPUE (fish/hr)', html)
		self.assertIn('>25.71</td>', html)
		self.assertIn('>0.00</td>', html)
		self.assertIn('>10.00</td>', html)
		self.assertRegex(
			html,
			r'Unknown Count</td>\s*<td class="text-end">0</td>\s*'
			r'<td class="text-end">&mdash;</td>',
		)
		self.assertRegex(
			html,
			r'Zero Effort</td>\s*<td class="text-end">2</td>\s*'
			r'<td class="text-end">&mdash;</td>',
		)


class IcEventCardFilterTests(SimpleTestCase):
	def test_initial_page_displays_first_50(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'))
		request.user = get_user_model()(username='test-user')
		events = [
			SimpleNamespace(event_id=i, effort_min=None, crew_lead=SimpleNamespace(leader=''))
			for i in range(75)
		]
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catches, \
				patch('kiccd_app.views.render', return_value=HttpResponse()) as render:
			queryset = objects.all.return_value.select_related.return_value
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catches.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value = []
			resolve(request.path).func(request)
		self.assertEqual(len(render.call_args.args[2]['events']), 50)
		catches.filter.assert_called_once_with(event__in=events[:50])
		queryset.filter.assert_not_called()
		queryset.order_by.assert_called_once_with('-event_date', 'crew_last_name', 'effort_num', 'event_id')

		ordered = IcEvent.objects.all()
		for annotation in queryset.annotate.call_args_list:
			ordered = ordered.annotate(**annotation.kwargs)
		ordered = ordered.order_by('-event_date', 'crew_last_name', 'effort_num', 'event_id')
		sql, params = ordered.values_list('event_id', flat=True).query.sql_with_params()
		with sqlite3.connect(':memory:') as db:
			db.create_function('REVERSE', 1, lambda value: value[::-1])
			db.create_function('STRPOS', 2, lambda value, needle: value.find(needle) + 1)
			db.execute('CREATE TABLE crews (crew_id INTEGER PRIMARY KEY, leader TEXT)')
			db.execute('CREATE TABLE ic_events (event_id INTEGER PRIMARY KEY, event_date TEXT, crew_lead_id INTEGER, effort_num INTEGER)')
			db.executemany('INSERT INTO crews VALUES (?, ?)', [(1, 'Zoe Adams'), (2, 'Alice Brown')])
			db.executemany('INSERT INTO ic_events VALUES (?, ?, ?, ?)', [
				(1, '2025-01-01', 2, 1), (2, '2025-01-01', 1, 2),
				(3, '2025-01-01', 1, 1), (4, '2026-01-01', 2, 1),
			])
			ids = [row[0] for row in db.execute(sql.replace('%s', '?'), params)]
		self.assertEqual(ids, [4, 3, 2, 1])

	def test_filters_return_all_matches(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {
			'year': '2024', 'season': 'Spring', 'month': '4', 'project': '1',
			'basin': '2', 'pool': '3',
		})
		request.user = get_user_model()(username='test-user')
		options = {
			'datez__cal_year': [2024], 'datez__ic_season': ['Spring'],
			'datez__ic_month1': [(4, 'April')], 'project_id': [(1, 'Project')],
			'site__basin_id': [(2, 'Basin')], 'site__pool_id': [(3, 'Pool')],
		}
		events = [
			SimpleNamespace(event_id=i, effort_min=Decimal('10'), crew_lead=SimpleNamespace(leader=''))
			for i in range(75)
		]
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catches, \
				patch('kiccd_app.views.render', return_value=HttpResponse()) as render:
			base = objects.all.return_value
			base.exclude.return_value = base
			def option_query(*ordering):
				query = MagicMock()
				query.values_list.side_effect = lambda field, *args, **kwargs: SimpleNamespace(
					distinct=lambda: options[field]
				)
				return query
			base.order_by.side_effect = option_query
			queryset = base.select_related.return_value
			queryset.filter.return_value = queryset
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catches.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value = []
			resolve(request.path).func(request)

		catches.filter.assert_called_once_with(event__in=events)
		queryset.order_by.assert_called_once_with('-event_date', 'crew_last_name', 'effort_num', 'event_id')
		self.assertEqual(queryset.filter.call_args_list, [
			call(datez__cal_year='2024'), call(datez__ic_season='Spring'),
			call(datez__ic_month1='4'), call(project_id='1'),
			call(site__basin_id='2'), call(site__pool_id='3'),
		])
		context = render.call_args.args[2]
		self.assertEqual(len(context['events']), 75)
		self.assertEqual(context['events'][-1].event_id, 74)
		self.assertTrue(context['filters_applied'])
		html = render_to_string('kiccd_app/pages/ic-event-cards.html', context, request=request)
		self.assertIn('value="2024" selected', html)
		self.assertIn('75 displayed', html)
		self.assertIn('year=2024&amp;season=Spring', html)
		self.assertIn('export=csv', html)
		self.assertIn('class="ti ti-download"', html)
		self.assertIn('data-bs-title="Download data from displayed events"', html)
		self.assertNotIn('aria-label="Event pages"', html)

	def test_empty_filter_submission_still_limits_to_50(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {'year': '', 'season': ''})
		request.user = get_user_model()(username='test-user')
		events = [
			SimpleNamespace(event_id=i, effort_min=None, crew_lead=SimpleNamespace(leader=''))
			for i in range(75)
		]
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catches, \
				patch('kiccd_app.views.render', return_value=HttpResponse()) as render:
			queryset = objects.all.return_value.select_related.return_value
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catches.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value = []
			resolve(request.path).func(request)
		context = render.call_args.args[2]
		self.assertFalse(context['filters_applied'])
		self.assertEqual(len(context['events']), 50)
		catches.filter.assert_called_once_with(event__in=events[:50])

	def test_invalid_filter_shows_error_instead_of_unfiltered_results(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {'year': 'not-a-year'})
		request.user = get_user_model()(username='test-user')
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catches, \
				patch('kiccd_app.views.render', return_value=HttpResponse()) as render:
			queryset = objects.all.return_value.select_related.return_value
			empty_queryset = queryset.none.return_value
			empty_queryset.annotate.return_value = empty_queryset
			empty_queryset.order_by.return_value = []
			catches.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value = []
			resolve(request.path).func(request)
		context = render.call_args.args[2]
		self.assertIn('year', context['filter_form'].errors)
		self.assertEqual(context['events'], [])
		queryset.none.assert_called_once()


class IcEventCardExportTests(SimpleTestCase):
	def make_event(self, event_id, **kwargs):
		event = IcEvent(
			event_id=event_id, project=Project(name='Test Project'),
			agency=Partner(name='Test Agency', abbrev='TA'), crew_lead=Crew(leader='Alex Smith'),
			site=SampleSite(name='Site', basin=Basin(name='Basin'), pool=Pool(name='Pool'),
							trib=Trib(name='Tributary')),
			gear=Gear(name='Gear'), effort_num=event_id, **kwargs,
		)
		event.crew_last_name = 'Smith'
		return event

	def test_export_requires_login(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {'export': 'csv'})
		request.user = AnonymousUser()
		self.assertEqual(resolve(request.path).func(request).status_code, 302)

	def test_unfiltered_export_is_limited_to_displayed_events(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {'export': 'csv'})
		request.user = get_user_model()(username='test-user')
		events = [self.make_event(i) for i in range(75)]
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catch_objects:
			queryset = objects.all.return_value.select_related.return_value
			queryset.select_related.return_value = queryset
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catch_objects.filter.return_value.select_related.return_value.order_by.return_value = []
			response = resolve(request.path).func(request)
		rows = list(csv.DictReader(StringIO(response.content.decode('utf-8'))))
		self.assertEqual(len(rows), 50)
		self.assertEqual(rows[-1]['Run/Net'], '49')
		catch_objects.filter.assert_called_once_with(event__in=events[:50])

	def test_export_includes_raw_catches_and_events_without_catches(self):
		request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {'export': 'csv'})
		request.user = get_user_model()(username='test-user')
		events = [
			self.make_event(1, event_date=date(2025, 1, 2), effort_min=Decimal('12.50'),
							latitude=Decimal('37.12345'), longitude=Decimal('-85.67890')),
			self.make_event(2, event_date=date(2025, 1, 1)),
		]
		events[0].site.name = '=formula'
		events[0].site.latitude = Decimal('38.00000')
		events[0].site.longitude = Decimal('-86.00000')
		events[1].crew_lead.leader = None
		events[1].crew_last_name = ''
		catches = [
			IcCatch(catch_id=3, event_id=1, species=FishSpecies(spp_id=5, name='Silver, Carp'),
					fish_sex=FishSex(sx_id=1, name='Female'), fish_count=4,
					length_mm=Decimal('25.1'), weight_g=Decimal('50.0')),
			IcCatch(catch_id=4, event_id=1, species=FishSpecies(spp_id=0, name='No Fish'),
					fish_sex=FishSex(sx_id=0, name='\tformula'), fish_count=0),
		]
		with patch('kiccd_app.views.IcEvent.objects') as objects, \
				patch('kiccd_app.views.IcCatch.objects') as catch_objects:
			queryset = objects.all.return_value.select_related.return_value
			queryset.select_related.return_value = queryset
			queryset.annotate.return_value = queryset
			queryset.order_by.return_value = events
			catch_objects.filter.return_value.select_related.return_value.order_by.return_value = catches
			response = resolve(request.path).func(request)

		self.assertEqual(response.status_code, 200)
		self.assertIn('text/csv', response['Content-Type'])
		self.assertIn('attachment;', response['Content-Disposition'])
		catch_objects.filter.assert_called_once_with(event__in=events)
		queryset.select_related.assert_called_once_with('agency', 'site__trib')
		catch_objects.filter.return_value.select_related.assert_called_once_with('species', 'fish_sex')
		reader = csv.DictReader(StringIO(response.content.decode('utf-8'), newline=''))
		rows = list(reader)
		self.assertEqual(reader.fieldnames, [
			'Date', 'Project', 'Agency', 'Crew Leader', 'Basin', 'Pool',
			'Tributary', 'Site Name', 'Event Latitude', 'Event Longitude',
			'Gear', 'Run/Net', 'Effort (min)',
			'Species', 'Sex', 'Length (mm)', 'Weight (g)', 'Count',
		])
		self.assertEqual(len(rows), 3)
		self.assertEqual(list(rows[0].values()), [
			'2025-01-02', 'Test Project', 'TA', 'Smith', 'Basin', 'Pool',
			'Tributary', "'=formula", '37.12345', '-85.67890', 'Gear', '1', '12.50',
			'Silver, Carp', 'Female', '25.1', '50.0', '4',
		])
		self.assertEqual(rows[1]['Species'], 'No Fish')
		self.assertEqual((rows[1]['Event Latitude'], rows[1]['Event Longitude']), ('37.12345', '-85.67890'))
		self.assertEqual(rows[1]['Sex'], "'\tformula")
		self.assertEqual(rows[1]['Count'], '0')
		self.assertEqual(rows[2]['Run/Net'], '2')
		self.assertEqual((rows[2]['Event Latitude'], rows[2]['Event Longitude']), ('', ''))
		self.assertEqual(rows[2]['Crew Leader'], '')
		self.assertEqual([rows[2][name] for name in ('Species', 'Sex', 'Length (mm)', 'Weight (g)', 'Count')], [''] * 5)

	def test_filtered_export_is_not_limited_and_invalid_filters_fail(self):
		events = [self.make_event(i) for i in range(75)]
		for year, expected_status in (('2024', 200), ('invalid', 400)):
			with self.subTest(year=year):
				request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'), {
					'year': year, 'export': 'csv',
				})
				request.user = get_user_model()(username='test-user')
				with patch('kiccd_app.views.IcEvent.objects') as objects, \
						patch('kiccd_app.views.IcCatch.objects') as catch_objects:
					base = objects.all.return_value
					base.order_by.return_value.values_list.return_value.distinct.return_value = [2024]
					queryset = base.select_related.return_value
					queryset.select_related.return_value = queryset
					queryset.filter.return_value = queryset
					queryset.annotate.return_value = queryset
					queryset.order_by.return_value = events
					catch_objects.filter.return_value.select_related.return_value.order_by.return_value = []
					response = resolve(request.path).func(request)
				self.assertEqual(response.status_code, expected_status)
				if expected_status == 200:
					self.assertEqual(len(list(csv.DictReader(StringIO(response.content.decode('utf-8'))))), 75)
					catch_objects.filter.assert_called_once_with(event__in=events)
				else:
					catch_objects.filter.assert_not_called()


class IcEventCatchDetailsTests(SimpleTestCase):
	def test_event_catches_and_admin_edit_permissions(self):
		event = IcEvent(event_id=17)
		catches = [
			IcCatch(catch_id=8, event_id=17, species=FishSpecies(name='<Carp>'),
					fish_sex=FishSex(name='Female'), fish_count=0, length_mm=Decimal('123.4')),
			IcCatch(catch_id=9, event_id=17, species=FishSpecies(name='Bass'),
					fish_sex=FishSex(name='Unknown'), fish_count=2),
		]
		url = reverse('kiccd_app:ic_event_catch_details', args=[17])
		for is_staff, permission, can_edit in ((True, True, True), (True, False, False), (False, True, False)):
			with self.subTest(is_staff=is_staff, permission=permission):
				request = RequestFactory().get(url)
				request.user = get_user_model()(username='test', is_staff=is_staff)
				request.user.has_perm = lambda perm: permission and perm == 'kiccd_app.change_iccatch'
				with patch('kiccd_app.views.get_object_or_404', return_value=event) as get_event, \
						patch('kiccd_app.views.IcCatch.objects') as objects:
					objects.filter.return_value.select_related.return_value.order_by.return_value = catches
					response = resolve(url).func(request, event_id=17)
				get_event.assert_called_once_with(IcEvent, pk=17)
				objects.filter.assert_called_once_with(event=event)
				self.assertContains(response, '&lt;Carp&gt;', html=False)
				self.assertContains(response, '123.4')
				self.assertContains(response, '<td>0</td>', html=False)
				self.assertContains(response, '<th>Species</th>', html=False)
				self.assertContains(response, '<th>Sex</th>', html=False)
				self.assertContains(response, '<th>Length (mm)</th>', html=False)
				self.assertContains(response, '<th>Weight (g)</th>', html=False)
				self.assertContains(response, '<th>Count</th>', html=False)
				self.assertNotContains(response, '<th>ID</th>', html=False)
				self.assertNotContains(response, '<th>Gonad Stage</th>', html=False)
				edit_url = reverse('admin:kiccd_app_iccatch_change', args=[8])
				if can_edit:
					self.assertContains(response, edit_url)
					self.assertContains(response, 'target="_blank"')
					self.assertContains(response, 'title="Edit this record (opens a new tab)"')
					self.assertContains(response, 'class="ti ti-pencil"')
					self.assertContains(response, reverse('admin:kiccd_app_iccatch_change', args=[9]))
				else:
					self.assertNotContains(response, edit_url)

	def test_empty_missing_and_anonymous(self):
		url = reverse('kiccd_app:ic_event_catch_details', args=[17])
		request = RequestFactory().get(url)
		request.user = AnonymousUser()
		self.assertEqual(resolve(url).func(request, event_id=17).status_code, 302)
		request.user = get_user_model()(username='test')
		with patch('kiccd_app.views.get_object_or_404', return_value=IcEvent(event_id=17)), \
				patch('kiccd_app.views.IcCatch.objects') as objects:
			objects.filter.return_value.select_related.return_value.order_by.return_value = []
			response = resolve(url).func(request, event_id=17)
		self.assertContains(response, 'No catch records entered')
		with patch('kiccd_app.views.get_object_or_404', side_effect=Http404):
			with self.assertRaises(Http404):
				resolve(url).func(request, event_id=17)

	def test_card_renders_details_button_for_event(self):
		for summary, message in (
			([], 'No fish captured during this effort.'),
			([{'species__name': 'Carp', 'total_count': 2}], '*Catch rate unavailable'),
		):
			with self.subTest(summary=summary):
				event = SimpleNamespace(event_id=17, species_summary=summary, event_date=date(2025, 1, 1),
										site=SimpleNamespace(name='Site'), effort_num=2)
				html = render_to_string('kiccd_app/pages/ic-event-cards.html', {'events': [event]})
				self.assertIn(reverse('kiccd_app:ic_event_catch_details', args=[17]), html)
				self.assertIn('data-bs-target="#eventCatchModal"', html)
				self.assertIn('title="View Catch Data"', html)
				self.assertIn('class="ti ti-eye"', html)
				self.assertLess(html.index(message), html.index('title="View Catch Data"'))
				self.assertNotIn('VIEW CATCH', html)
				self.assertNotIn('card-footer', html)

	def test_event_edit_link_requires_admin_change_access(self):
		event = SimpleNamespace(event_id=17, species_summary=[], event_date=date(2025, 1, 1),
								site=SimpleNamespace(name='Site'), effort_num=2)
		url = reverse('admin:kiccd_app_icevent_change', args=[17])
		for is_active, is_staff, permission, can_edit in (
			(True, True, True, True), (True, True, False, False),
			(True, False, True, False), (False, True, True, False),
		):
			with self.subTest(is_active=is_active, is_staff=is_staff, permission=permission):
				request = RequestFactory().get(reverse('kiccd_app:ic_event_cards'))
				request.user = get_user_model()(username='test', is_active=is_active, is_staff=is_staff)
				request.user.has_perm = lambda perm: permission and perm == 'kiccd_app.change_icevent'
				html = render_to_string('kiccd_app/pages/ic-event-cards.html', {'events': [event]}, request=request)
				if can_edit:
					self.assertIn(url, html)
					self.assertIn('target="_blank" rel="noopener noreferrer"', html)
					self.assertIn('onclick="event.stopPropagation()"', html)
					self.assertLess(html.index(url), html.index('event-map-btn'))
				else:
					self.assertNotIn(url, html)


class CfDailyCatchRateTitleTests(SimpleTestCase):
	def test_both_chart_titles_use_selected_year(self):
		for year in (2024, 2026):
			with self.subTest(year=year):
				html = render_to_string('kiccd_app/pages/cf-daily-catch-rate.html', {
					'selected_year': year,
					'year_options': [2026, 2024],
					'chart_data': {'categories': [], 'series': []},
				})
				self.assertIn(
					f"const chartTitle = 'Contract Fishing Results | {year} Mean Harvest Rates (Carp/Day)'",
					html,
				)
				self.assertEqual(html.count('text: chartTitle'), 2)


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
