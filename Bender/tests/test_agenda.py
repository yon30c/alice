import tempfile
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from bender.agenda import handle_agenda, interval, natural_agenda_query
from bender.clock import handle_time, local_appointment, time_context
from bender.core import AssistantError, Conversation
from bender.memory import MemoryError, handle_command
from server.memory_store import MemoryStore, StoreError
from server.agenda_store import AgendaStore


class AgendaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agenda-test-', dir=Path.cwd())
        self.path = Path(self.temp.name) / 'memory.sqlite3'
        self.memory = MemoryStore(self.path)
        self.stamp = 1800000000
        self.store = AgendaStore(self.memory, clock=lambda: self.stamp)

    def tearDown(self): self.temp.cleanup()

    def add(self, delta=3600, lead=15):
        return self.store.add('Revisar Bender', self.stamp + delta, lead)

    def test_persistence_deduplication_and_memory_isolation(self):
        self.memory.save('Mi proyecto se llama Faro')
        row = self.add()
        self.assertEqual(row['id'], self.add()['id'])
        restored = AgendaStore(MemoryStore(self.path), clock=lambda: self.stamp)
        self.assertEqual(restored.listing()['items'][0]['title'], 'Revisar Bender')
        self.assertEqual(self.memory.health()['count'], 1)

    def test_reminder_not_before_lead_and_exact_boundary(self):
        row = self.add(delta=3600, lead=15)
        self.assertEqual(self.store.due(), [])
        self.stamp += 2700
        self.assertEqual(self.store.due()[0]['id'], row['id'])
        self.assertEqual(AgendaStore(MemoryStore(self.path), clock=lambda: self.stamp).due()[0]['id'], row['id'])

    def test_overdue_notice_survives_restart_until_ack(self):
        row = self.add(delta=60, lead=0)
        self.stamp += 86400
        self.assertEqual(self.store.due()[0]['id'], row['id'])
        receipts = [{'id': row['id'], 'revision': row['revision']}]
        self.store.acknowledge(receipts)
        self.assertEqual(AgendaStore(MemoryStore(self.path), clock=lambda: self.stamp).due(), [])
        self.assertEqual(self.store.listing()['items'][0]['state'], 'pendiente')

    def test_stale_ack_cannot_suppress_reprogrammed_notice(self):
        row = self.add(delta=600, lead=15)
        receipt = {'id': row['id'], 'revision': row['revision']}
        changed = self.store.change(row['id'], 'reprogramar', self.stamp + 700, 15)
        self.assertEqual(self.store.acknowledge([receipt]), [])
        self.assertEqual(self.store.due()[0]['revision'], changed['revision'])

    def test_early_ack_does_not_discard_future_notice(self):
        row = self.add()
        self.assertEqual(self.store.acknowledge([{'id': row['id'], 'revision': row['revision']}]), [])
        self.stamp += 3600
        self.assertEqual(len(self.store.due()), 1)

    def test_cancel_complete_and_delete_affect_only_selected_appointment(self):
        memory = self.memory.save('Recuerdo independiente')
        first = self.add(delta=600)
        second = self.add(delta=700)
        self.store.change(first['id'], 'cancelar')
        self.assertEqual([r['id'] for r in self.store.due()], [second['id']])
        self.store.change(second['id'], 'completar')
        self.assertEqual(self.store.due(), [])
        self.assertEqual(self.store.listing(state='cancelada')['items'][0]['id'], first['id'])
        self.store.change(first['id'], 'eliminar')
        self.assertEqual(len(self.store.listing(state='todas')['items']), 1)
        self.assertEqual(self.memory.search('independiente')[0]['id'], memory['id'])

    def test_range_is_start_inclusive_end_exclusive(self):
        row = self.add()
        self.assertEqual(self.store.listing(row['starts_at'], row['starts_at']+1)['total'], 1)
        self.assertEqual(self.store.listing(row['starts_at']-1, row['starts_at'])['total'], 0)

    def test_invalid_timing_and_ids_are_rejected(self):
        for starts, lead in [(self.stamp-1, 15), (True, 15), (self.stamp+100, -1), (self.stamp+100, True),
                             (self.stamp+100, 10081), ('tomorrow', 15)]:
            with self.assertRaises(StoreError): self.store.add('Cita', starts, lead)
        with self.assertRaises(StoreError): self.store.change(True, 'eliminar')
        with self.assertRaises(StoreError): self.store.acknowledge([{'id': 1, 'revision': False}])
        self.assertEqual(self.store.listing()['total'], 0)

    def test_invalid_ack_batch_is_atomic(self):
        row = self.add(delta=60)
        with self.assertRaises(StoreError):
            self.store.acknowledge([{'id': row['id'], 'revision': 1}, {'id': False, 'revision': 1}])
        self.assertEqual(len(self.store.due()), 1)


class ClockAndCommandTests(unittest.TestCase):
    def test_clock_answers_are_written_by_model_using_real_clock(self):
        model, memory = Mock(), Mock()
        model.reply.return_value = 'Respuesta redactada por la IA'
        instant = datetime(2026, 10, 18, 0, 1, 2, tzinfo=timezone(timedelta(hours=-4)))
        with patch('bender.clock.now', return_value=instant):
            chat = Conversation(model, '', memory=memory)
            self.assertEqual(chat.ask('¿Qué hora es?'), 'Respuesta redactada por la IA')
            self.assertIn('00:01:02', chat.last_result)
            chat.ask('¿Qué día es hoy?')
            self.assertIn('domingo 18 de octubre de 2026', chat.last_result)
        self.assertEqual(model.reply.call_count, 2)
        self.assertFalse(memory.mock_calls)

    def test_context_is_refreshed_across_midnight(self):
        model = Mock()
        model.reply.return_value = 'Respuesta'
        chat = Conversation(model, '', memory=None)
        first = datetime(2026, 10, 17, 23, 59, tzinfo=timezone.utc)
        with patch('bender.clock.now', return_value=first): chat.ask('Hola')
        with patch('bender.clock.now', return_value=first+timedelta(minutes=2)): chat.ask('Otra consulta')
        self.assertIn('Hoy=2026-10-17', model.reply.call_args_list[0].args[0])
        self.assertIn('Hoy=2026-10-18', model.reply.call_args_list[1].args[0])

    def test_tomorrow_crosses_year_boundary_and_uses_local_timezone(self):
        instant = datetime(2026, 12, 31, 22, 0).astimezone()
        starts = local_appointment('mañana', '09:30', instant)
        result = datetime.fromtimestamp(starts)
        self.assertEqual((result.year, result.month, result.day, result.hour, result.minute), (2027, 1, 1, 9, 30))

    def test_invalid_dates_and_past_times(self):
        instant = datetime(2026, 10, 18, 20, 0).astimezone()
        for date, hour in [('hoy', '19:00'), ('2026-02-30', '09:00'), ('mañana', '25:00')]:
            with self.assertRaises(ValueError): local_appointment(date, hour, instant)

    def test_local_day_interval_contains_no_next_day(self):
        selected = datetime(2026, 10, 18).date()
        start, end = interval(selected)
        self.assertEqual(datetime.fromtimestamp(start).date(), selected)
        self.assertEqual(datetime.fromtimestamp(end).date(), selected+timedelta(days=1))

    def test_create_uses_explicit_lead_then_requests_model_wording(self):
        memory, model = Mock(), Mock()
        model.reply.return_value = 'Cita #8 lista, jefe.'
        memory.agenda_add.return_value = {'id': 8, 'title': 'Probar voz', 'starts_at': 1800000000,
                                         'state': 'pendiente', 'remind_minutes': 30}
        with patch('bender.agenda.local_appointment', return_value=1800000000):
            answer = Conversation(model, '', memory=memory).ask('Agenda cita mañana a las 18:30 avisar 30 min antes: Probar voz')
        memory.agenda_add.assert_called_once_with('Probar voz', 1800000000, 30)
        self.assertIn('#8', answer)
        model.reply.assert_called_once()

    def test_failed_creation_sends_failure_to_model(self):
        memory, model = Mock(), Mock()
        model.reply.return_value = 'No pude guardar la cita.'
        memory.agenda_add.side_effect = MemoryError('Servidor desconectado')
        with patch('bender.agenda.local_appointment', return_value=1800000000):
            Conversation(model, '', memory=memory).ask('Agenda cita mañana a las 18:30: Probar voz')
        result = json.loads(model.reply.call_args.args[1][0]['content'])['resultado_verificado']
        self.assertIn('No se confirmó', result)

    def test_listing_question_and_invalid_command(self):
        memory = Mock()
        memory.agenda_list.return_value = {'items': [], 'total': 0}
        handle_agenda(memory, '¿Qué citas tengo mañana?')
        self.assertEqual(memory.agenda_list.call_count, 1)
        self.assertIn('No cambié nada', handle_agenda(memory, 'Agenda cita mañana: Probar')[0])
        memory.agenda_add.assert_not_called()

    def test_disabled_agenda_is_explicit(self):
        model = Mock()
        model.reply.return_value = 'La memoria está desactivada.'
        chat = Conversation(model, '', memory=None)
        chat.ask('Mi agenda')
        self.assertIn('Activa la memoria', chat.last_result)
        model.reply.assert_called_once()

    def test_natural_agenda_questions_use_real_data_without_extra_order(self):
        for question in ('que tengo en mi agenda', '¿Qué tengo en mi agenda?',
                         'Bender, dime qué tengo en mi agenda', '¿Qué hay en la agenda?',
                         'Muéstrame mi agenda, por favor', '¿Qué tengo en agenda?'):
            with self.subTest(question=question):
                memory, model = Mock(), Mock()
                memory.agenda_list.return_value = {'items': [], 'total': 0}
                model.reply.return_value = 'Tu agenda está libre, jefe.'
                chat = Conversation(model, 'Personalidad', memory)
                self.assertEqual(chat.ask(question), 'Tu agenda está libre, jefe.')
                memory.agenda_list.assert_called_once_with(None, None, 'pendiente')
                memory.relevant.assert_not_called()
                memory.agenda_add.assert_not_called()
                self.assertIn('No hay citas', chat.last_result)
                self.assertIn('No pidas permiso', model.reply.call_args.args[0])

    def test_natural_relative_dates_filter_only_requested_day(self):
        instant = datetime(2026, 12, 31, 20, 0).astimezone()
        for question, offset in [('¿Qué tengo hoy?', 0), ('¿Tengo algo mañana?', 1),
                                  ('que tengo manana en mi agenda', 1),
                                  ('Bender, dime qué tengo en mi agenda para mañana', 1),
                                  ('Mi agenda de hoy', 0)]:
            with self.subTest(question=question):
                memory = Mock()
                memory.agenda_list.return_value = {'items': [], 'total': 0}
                with patch('bender.agenda.now', return_value=instant):
                    handle_agenda(memory, question)
                start, end = interval(instant.date() + timedelta(days=offset))
                memory.agenda_list.assert_called_once_with(start, end, 'pendiente')

    def test_mentions_quotes_and_negation_are_not_agenda_queries(self):
        for question in ('No consultes mi agenda', '¿Qué significa "qué tengo en mi agenda"?',
                         'Explica cómo funciona la agenda', 'Cancela mi agenda',
                         'Crea nota: qué tengo en mi agenda', 'Tengo algo que contarte'):
            with self.subTest(question=question):
                self.assertIsNone(natural_agenda_query(question))

    def test_natural_query_passes_actual_appointments_to_model(self):
        memory, model = Mock(), Mock()
        memory.agenda_list.return_value = {'items': [{'id': 17, 'title': 'Revisar Bender',
            'starts_at': 1800000000, 'state': 'pendiente', 'remind_minutes': 15}], 'total': 1}
        model.reply.return_value = 'Tienes la cita #17 para revisar Bender.'
        answer = Conversation(model, '', memory).ask('¿Qué tengo en mi agenda?')
        result = json.loads(model.reply.call_args.args[1][0]['content'])['resultado_verificado']
        self.assertIn('#17', result)
        self.assertIn('Revisar Bender', result)
        self.assertIn('#17', answer)

    def test_natural_query_does_not_invent_empty_agenda_on_connection_failure(self):
        memory, model = Mock(), Mock()
        model.reply.return_value = 'No pude consultar la agenda.'
        memory.agenda_list.side_effect = MemoryError('Servidor desconectado')
        Conversation(model, '', memory).ask('¿Qué tengo en mi agenda?')
        result = json.loads(model.reply.call_args.args[1][0]['content'])['resultado_verificado']
        self.assertIn('Servidor desconectado', result)
        self.assertNotIn('No hay citas', result)


if __name__ == '__main__': unittest.main()
