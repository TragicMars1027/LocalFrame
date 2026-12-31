import os, unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF, QAction
from PySide6.QtWidgets import QApplication
from predictive_menu import PredictiveMenu, CONE_DELAY_MS


class MenuConeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _menu(self):
        menu = PredictiveMenu('root')
        menu.addAction(QAction('one', menu))
        menu.addAction(QAction('two', menu))
        menu.resize(150, 120)
        # Anchor at the left edge; submenu near edge is the vertical x=100.
        menu._cone = QPolygonF([QPointF(10, 60), QPointF(100, 20), QPointF(100, 100)])
        return menu

    def test_cone_contains_corridor_but_not_away(self):
        menu = self._menu()
        self.assertTrue(menu._cone_contains(QPointF(50, 58)))
        self.assertFalse(menu._cone_contains(QPointF(10, 110)))
        menu.close()

    def test_inside_cone_defers_switch_until_delay_commit(self):
        menu = self._menu()
        first, second = menu.actions()
        menu.setActiveAction(first)
        menu._mouse_pos = QPointF(50, 58)

        route = menu._route_hover(QPointF(50, 58), second)
        self.assertEqual(route, 'defer')
        self.assertTrue(menu._cone_timer.isActive())
        self.assertEqual(menu.activeAction(), first)

        # Dwell timer fires while still inside the cone.
        menu._commit_pending_hover()
        self.assertIs(menu.activeAction(), second)
        menu.close()

    def test_leaving_cone_allows_immediate_switch_and_cancels_pending(self):
        menu = self._menu()
        first, second = menu.actions()
        menu.setActiveAction(first)
        menu._mouse_pos = QPointF(50, 58)
        self.assertEqual(menu._route_hover(QPointF(50, 58), second), 'defer')

        outside = QPointF(10, 115)
        route = menu._route_hover(outside, second)
        self.assertEqual(route, 'native')
        self.assertFalse(menu._cone_timer.isActive())
        self.assertIsNone(menu._pending_action)

        # A late timeout must not resurrect the cancelled switch.
        menu._mouse_pos = outside
        menu._commit_pending_hover()
        self.assertIs(menu.activeAction(), first)
        menu.close()

    def test_delay_is_300ms(self):
        menu = self._menu()
        self.assertEqual(menu._cone_timer.interval(), CONE_DELAY_MS)
        menu.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
