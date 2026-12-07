"""Lightweight procedural particle avatar; no GPU, images or downloads required."""
import math
import random

CORE_STYLES = {
    'resonancia': ('Resonancia', 'Dos velos de energía. Cian, violeta y un corazón blanco.'),
    'canalla': ('Canalla', 'Metal oscuro, mirada ámbar y una calma sospechosa.'),
    'umbral': ('Umbral', 'Una cinta de luz imposible, suspendida entre órbitas.'),
}


class ParticleCore:
    def __init__(self, canvas, style='resonancia'):
        self.canvas = canvas
        self.points = []
        self.style = style if style in CORE_STYLES else 'resonancia'
        rng = random.Random(41)
        canvas.configure(bg='#030609')
        if self.style == 'canalla':
            self.build_canalla(rng)
            return
        if self.style == 'umbral':
            self.build_umbral(rng)
            return
        self.rings = [canvas.create_line(0, 0, 1, 1, fill=color, dash=(2, 9))
                      for color in ('#102333', '#17152c')]
        for side, color in ((-1, '#06c7d3'), (1, '#9c52ed')):
            for _ in range(850):
                u = rng.uniform(-1, 1)
                shell = 27 + 72 * math.cos(math.pi * u / 2) ** 1.6 + 8 * math.sin(u * math.pi * 3)
                x = side * (shell * rng.uniform(.82, 1.02) + rng.gauss(0, 2)) + math.sin(u*math.pi)*18
                y = u * 137
                size = rng.choice((.6, .8, 1.0))
                self.add(x, y, size, color, rng.random() * math.tau, 'shell')
            for _ in range(65):
                self.add(side * rng.uniform(20, 138), rng.uniform(-160, 160), .6,
                         '#08414c' if side < 0 else '#39204e', rng.random() * math.tau, 'halo')
        for _ in range(150):
            angle = rng.random() * math.tau
            radius = min(21, abs(rng.gauss(0, 8)))
            self.add(math.cos(angle) * radius * 1.6, math.sin(angle) * radius * .65, .85,
                     rng.choice(('#ffffff', '#b4dce6', '#e1dcfa')), angle, 'core')
        self.anchor = canvas.create_oval(148, 178, 152, 182, fill='#ffffff', outline='')

    def add(self, x, y, size, color, phase, kind):
        item = self.canvas.create_oval(0, 0, 0, 0, fill=color, outline='')
        self.points.append((item, x, y, size, phase, kind))

    def render(self, seconds, state='idle'):
        if self.style == 'canalla':
            return self.render_canalla(seconds, state)
        if self.style == 'umbral':
            return self.render_umbral(seconds, state)
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        cx, cy = width / 2, height / 2
        scale = min(width / 300, height / 360)
        speed, strength = {'idle': (.65, .025), 'thinking': (2.2, .055),
                           'listening': (1.5, .08), 'speaking': (4.3, .1)}.get(state, (.65, .025))
        breath = 1 + strength * math.sin(seconds * speed)
        for index, ring in enumerate(self.rings):
            tilt = (-.24 if index else .24) + math.sin(seconds*.16)*.04
            path = []
            for i in range(81):
                u = i*math.tau/80
                x, y = 105*math.cos(u), 153*math.sin(u)
                path.append((x*math.cos(tilt)-y*math.sin(tilt), x*math.sin(tilt)+y*math.cos(tilt)))
            self.place_line(ring, path, cx, cy, scale)
        for item, x, y, size, phase, kind in self.points:
            flutter = math.sin(seconds * speed + phase + y * .025)
            if kind == 'core':
                angle = seconds * .35
                px = (x * math.cos(angle) - y * math.sin(angle)) * breath
                py = (x * math.sin(angle) + y * math.cos(angle)) * breath
            else:
                px = x * breath + flutter * (2 if kind == 'shell' else 4)
                py = y + math.cos(seconds * speed * .5 + phase) * 2.5
            px, py, radius = cx + px * scale, cy + py * scale, max(.5, size * scale)
            self.canvas.coords(item, px-radius, py-radius, px+radius, py+radius)
        self.canvas.coords(self.anchor, cx-2*scale, cy-2*scale, cx+2*scale, cy+2*scale)

    def viewport(self):
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        return width / 2, height / 2, min(width / 300, height / 360)

    def place_line(self, item, points, cx, cy, scale):
        self.canvas.coords(item, *(value for x, y in points for value in (cx+x*scale, cy+y*scale)))

    def build_canalla(self, rng):
        self.armour = []
        # Broken, slightly tilted orbital plates, with a warmer inner edge.
        for ring, radius in enumerate((113, 98, 79)):
            for section in range(12):
                start = section * math.tau / 12 + .05
                width = .32 if ring != 1 else .19
                points = [(math.cos(start+i*width/6)*radius, math.sin(start+i*width/6)*radius*.90) for i in range(7)]
                color = ('#53636d' if section % 3 else '#94a3a9') if ring == 0 else ('#b47b36' if ring == 1 else '#253a42')
                item = self.canvas.create_line(0, 0, 1, 1, fill=color, width=2 if ring != 1 else 3)
                self.armour.append((item, points, ring))
        self.lens = self.canvas.create_oval(0, 0, 1, 1, fill='#0a1115', outline='#33434a', width=2)
        self.slits = [self.canvas.create_line(0, 0, 1, 1, fill=color, width=width)
                      for color, width in (('#372918', 14), ('#a97837', 7), ('#ffce77', 2))]
        self.spark = self.canvas.create_oval(0, 0, 1, 1, fill='#fff0b9', outline='')
        self.lower = [self.canvas.create_line(0, 0, 1, 1, fill='#715735', width=2) for _ in range(9)]
        for _ in range(340):
            a = rng.uniform(0, math.tau)
            radius = rng.uniform(86, 136)
            self.add(math.cos(a)*radius, math.sin(a)*radius, rng.choice((.55, .8)),
                     rng.choice(('#79512d', '#3a5159', '#d1a45f')), a, 'dust')
        self.anchor = self.spark

    def render_canalla(self, seconds, state):
        cx, cy, scale = self.viewport()
        active = state != 'idle'
        tilt = -.12 + math.sin(seconds*.38)*.035
        breath = 1 + math.sin(seconds*(2 if active else .65))*(.035 if active else .012)
        def rotate(points, angle):
            return [((x*math.cos(angle)-y*math.sin(angle))*breath,
                     (x*math.sin(angle)+y*math.cos(angle))*breath) for x, y in points]
        for item, points, ring in self.armour:
            turn = tilt + (seconds*(.16 if ring == 1 else -.055) if active else math.sin(seconds*.25)*.025)
            self.place_line(item, rotate(points, turn), cx, cy, scale)
        self.canvas.coords(self.lens, cx-66*scale, cy-61*scale, cx+66*scale, cy+61*scale)
        for item in self.slits:
            self.place_line(item, rotate([(-43, -8), (-19, -3), (12, -5), (43, -13)], tilt), cx, cy, scale)
        look = 12 + math.sin(seconds*.42)*6
        self.canvas.coords(self.spark, cx+(look-3)*scale, cy-12*scale, cx+(look+3)*scale, cy-5*scale)
        for index, item in enumerate(self.lower):
            x = (index-4)*7
            height = 2 + (abs(math.sin(seconds*5+index*.6))*10 if state == 'speaking' else 1.5)
            self.place_line(item, [(x, 29-height), (x, 29+height)], cx, cy, scale)
        for item, x, y, size, phase, kind in self.points:
            a = math.sin(seconds*.35+phase)*.045
            px, py = x*math.cos(a)-y*math.sin(a), x*math.sin(a)+y*math.cos(a)
            px, py = cx+px*scale, cy+py*scale
            self.canvas.coords(item, px-size*scale, py-size*scale, px+size*scale, py+size*scale)

    def build_umbral(self, rng):
        self.ribbon = []
        self.orbits = []
        for band in range(3):
            item = self.canvas.create_line(0, 0, 1, 1, fill=('#272e46', '#3b263c', '#173d45')[band], width=1)
            self.orbits.append((item, band))
        for i in range(300):
            u = i * math.tau / 300
            for offset, color, width in ((-.045, '#65798e', 1), (0, '#ffe4e8', 1.5), (.045, '#ec6f94', 1)):
                item = self.canvas.create_line(0, 0, 1, 1, fill=color, width=width)
                self.ribbon.append((item, u, offset))
        for _ in range(85):
            angle = rng.random()*math.tau
            self.add(math.cos(angle)*rng.uniform(25, 135), math.sin(angle)*rng.uniform(25, 150), .65,
                     rng.choice(('#44546d', '#65415e', '#376269')), angle, 'dust')
        self.anchor = self.canvas.create_oval(0, 0, 1, 1, fill='#d9f9ff', outline='')

    def render_umbral(self, seconds, state):
        cx, cy, scale = self.viewport()
        speed = {'idle': .16, 'thinking': .42, 'listening': .27, 'speaking': .38}.get(state, .16)
        turn = seconds*speed
        lift = math.sin(seconds*.55)*.12
        def project(u, offset=0):
            radius = 2 + .62*math.cos(3*u)
            x, y, z = radius*math.cos(2*u), radius*math.sin(2*u), .95*math.sin(3*u)+offset
            x, z = x*math.cos(turn)-z*math.sin(turn), x*math.sin(turn)+z*math.cos(turn)
            y, z = y*math.cos(.8+lift)-z*math.sin(.8+lift), y*math.sin(.8+lift)+z*math.cos(.8+lift)
            perspective = 7/(7+z)
            return x*39*perspective, y*39*perspective
        for item, band in self.orbits:
            points = []
            for i in range(81):
                u = i*math.tau/80
                angle = band*math.pi/3+turn*.25
                x, y = 128*math.cos(u), 42*math.sin(u)
                points.append((x*math.cos(angle)-y*math.sin(angle), x*math.sin(angle)+y*math.cos(angle)))
            self.place_line(item, points, cx, cy, scale)
        for item, u, offset in self.ribbon:
            self.place_line(item, [project(u, offset), project(u+math.tau/300, offset)], cx, cy, scale)
        for item, x, y, size, phase, kind in self.points:
            px = cx+(x+math.sin(seconds*.4+phase)*3)*scale
            py = cy+(y+math.cos(seconds*.3+phase)*3)*scale
            self.canvas.coords(item, px-size*scale, py-size*scale, px+size*scale, py+size*scale)
        self.canvas.coords(self.anchor, cx-1.2*scale, cy-1.2*scale, cx+1.2*scale, cy+1.2*scale)
