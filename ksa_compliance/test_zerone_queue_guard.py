"""I1 of the PR 7 security review, on a site: only a ZATCA manager (System Manager with write on ZATCA Business
Settings, as D-20261124-209) may queue the sending run, and only by POST. The job itself is never queued:
frappe.enqueue is mocked."""

from unittest import mock

import frappe

from ksa_compliance import background_jobs
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

USER = '_zs-queue@example.com'


def _user(email, roles):
    doc = frappe.new_doc('User')
    doc.name = doc.email = email
    doc.first_name, doc.enabled, doc.user_type = email.split('@')[0], 1, 'System User'
    doc.db_insert()
    for i, role in enumerate(roles, 1):
        has_role = frappe.new_doc('Has Role')
        has_role.name = f'{email}-{role}'
        has_role.parent, has_role.parenttype, has_role.parentfield, has_role.idx, has_role.role = (
            email,
            'User',
            'roles',
            i,
            role,
        )
        has_role.db_insert()


class TestQueueGuard(ZeroneSiteTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(frappe.set_user, 'Administrator')
        enqueue = mock.patch.object(background_jobs.frappe, 'enqueue')
        self.enqueue = enqueue.start()
        self.addCleanup(enqueue.stop)

    def test_post_only(self):
        self.assertEqual(
            frappe.allowed_http_methods_for_whitelisted_func[background_jobs.add_batch_to_background_queue], ['POST']
        )

    def test_a_zatca_manager_queues_the_run(self):
        background_jobs.add_batch_to_background_queue('2026-11-29')
        self.enqueue.assert_called_once()
        # a run a person started is never held back by a refused certificate's wait (#27 review B2)
        self.assertIs(self.enqueue.call_args.kwargs.get('ignore_backoff'), True)

    def test_a_user_without_the_role_is_refused(self):
        _user(USER, ('Accounts Manager',))
        frappe.set_user(USER)
        with self.assertRaises(frappe.PermissionError):
            background_jobs.add_batch_to_background_queue('2026-11-29')
        self.enqueue.assert_not_called()

    def test_the_role_without_write_on_the_settings_is_refused(self):
        _user(USER, ('System Manager',))
        frappe.set_user(USER)
        with (
            mock.patch.object(background_jobs.frappe, 'has_permission', return_value=False),
            self.assertRaises(frappe.PermissionError),
        ):
            background_jobs.add_batch_to_background_queue('2026-11-29')
        self.enqueue.assert_not_called()

    def test_guest_is_refused(self):
        frappe.set_user('Guest')
        with self.assertRaises(frappe.PermissionError):
            background_jobs.add_batch_to_background_queue('2026-11-29')
        self.enqueue.assert_not_called()
