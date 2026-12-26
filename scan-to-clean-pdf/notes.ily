\version "2.25.12"
% Общая база для набора нот гитары. Инструкция: notes.md, образец листа: notes-example.ly.
% Размер стана задать в листе ДО \include. Всё ниже можно переопределить в листе ПОСЛЕ \include.

\paper {
  #(set-paper-size "a4")
  property-defaults.fonts.serif = "P052"
  left-margin = 15\mm right-margin = 13\mm top-margin = 12\mm bottom-margin = 12\mm
  indent = 7\mm ragged-bottom = ##f ragged-last-bottom = ##f ragged-last = ##f
  markup-system-spacing.basic-distance = #12
  system-system-spacing.basic-distance = #18 system-system-spacing.padding = #1.6
  last-bottom-spacing.basic-distance = #5
  oddHeaderMarkup = ##f evenHeaderMarkup = ##f oddFooterMarkup = ##f evenFooterMarkup = ##f
  bookTitleMarkup = ##f scoreTitleMarkup = ##f
}
\header { tagline = ##f }

%% размеры цифр и букв (в листе: digSize = #-0.5)
digSize = #-0.8   % пальцы левой руки
rhSize  = #0.2    % p i m a
strSize = #-0.3   % струна в кружке
ladSize = #0.5    % позиция с пунктиром

%% ЛЕВАЯ РУКА. x y = центр знака от центра головки, в промежутках стана. Ставить внутри < >: <g'\fu "2">
#(define ((put x y) grob)   ; LilyPond сам двигает пальцы, поэтому ставим на место после вёрстки
  (let ((hx (ly:grob-parent grob X)) (hy (ly:grob-parent grob Y)))
    (ly:grob-translate-axis! grob (- (+ 0.65 x) (ly:grob-relative-coordinate grob hx X)) X)
    (ly:grob-translate-axis! grob (- y (ly:grob-relative-coordinate grob hy Y)) Y)))
at = #(define-event-function (x y m) (number? number? markup?)
  #{ -\tweak after-line-breaking #(put x y) -\tweak extra-spacing-width #'(+inf.0 . -inf.0) \finger #m #})
fx = #(define-event-function (x y n) (number? number? string?)
  #{ \at #x #y \markup \general-align #Y #CENTER \halign #CENTER \fontsize #digSize #n #})
fu = #(define-event-function (n) (string?) #{ \fx #-0.5 #1.6 #n #})    % слева сверху
fd = #(define-event-function (n) (string?) #{ \fx #0.55 #-1.6 #n #})   % справа снизу

%% скобка барэ: крючок сверху на высоте top, линия вниз до bot
barre = #(define-event-function (x top bot) (number? number? number?)
  #{ -\tweak after-line-breaking #(put x (/ (+ top bot) 2)) -\tweak extra-spacing-width #'(-0.2 . 0.0)
     \finger \markup \override #'(thickness . 1.2) \path #0.13 #`((moveto 1.0 ,top) (lineto 0 ,top) (lineto 0 ,bot)) #})

%% СТРУНА В КРУЖКЕ: \str "3" под нотой, \strx x y "3" в точном месте внутри < >
#(define (circled n) #{ \markup \fontsize #strSize \override #'(circle-padding . 0.25) \override #'(thickness . 1.6) \circle #n #})
str = #(define-event-function (n) (string?) #{ -\tweak self-alignment-X #CENTER -\tweak parent-alignment-X #CENTER
  -\tweak outside-staff-priority #900 _\markup #(circled n) #})
strx = #(define-event-function (x y n) (number? number? string?)
  #{ \at #x #y \markup \general-align #Y #CENTER \halign #CENTER #(circled n) #})

%% ПРАВАЯ РУКА: ^\rr "i" над нотой, _\rr "p" под нотой
rr = #(define-event-function (t) (markup?) #{ -\tweak self-alignment-X #CENTER -\tweak parent-alignment-X #CENTER
  -\markup \halign #CENTER \with-dimension #Y #'(0 . 1.15) \fontsize #rhSize #t #})

%% ПОЗИЦИЯ: \pos "II" одна цифра над нотой; \lad "IV" ... \stopTextSpan с пунктиром и крючком (ещё "Fl. XII")
pos = #(define-event-function (t) (string?) #{ -\tweak self-alignment-X #CENTER -\tweak parent-alignment-X #CENTER
  -\tweak outside-staff-priority #600 -\tweak staff-padding #2.6 ^\markup \bold \fontsize #-1.5 #t #})
lad = #(define-event-function (t) (string?)
  #{ -\tweak bound-details.left.text \markup \upright { \fontsize #ladSize #t \hspace #0.3 } \startTextSpan #})

%% ФЛАЖОЛЕТЫ ромбами: \flOn ... \flOff
flOn = \override NoteHead.style = #'harmonic-black
flOff = \revert NoteHead.style

%% ДВА ГОЛОСА в такте, паузы на одной высоте: \two { верхний } { нижний }
two = #(define-music-function (u l) (ly:music? ly:music?)
  #{ << { \override Rest.staff-position = #6 #u } \\ { \override Rest.staff-position = #-6 #l } >> #})

\layout {
  \context { \Score
    \override BarNumber.font-size = #-0.8 \override BarNumber.self-alignment-X = #LEFT \override BarNumber.padding = #1.2
    \override MetronomeMark.padding = #2
    \override SpacingSpanner.base-shortest-duration = #(ly:make-moment 1/8) }
  \context { \Voice
    fingeringOrientations = #'(left)
    \override Fingering.font-encoding = #'latin1 \override Fingering.font-size = #0 \override Fingering.staff-padding = #'()
    \override TextSpanner.style = #'dashed-line
    \override TextSpanner.dash-period = #1.6 \override TextSpanner.dash-fraction = #0.5
    \override TextSpanner.bound-details.left.stencil-align-dir-y = #CENTER
    \override TextSpanner.bound-details.right.text = \markup \draw-line #'(0 . -0.7)
    \override TextSpanner.bound-details.right.padding = #-1.2
    \override BreathingSign.text = \markup \fontsize #3 \musicglyph "scripts.rcomma" \override BreathingSign.Y-offset = #3.4
    \override Beam.damping = #2
    % штили длиннее стандартных примерно на промежуток, вверх и вниз (правило Виталия)
    \override Stem.details.beamed-lengths = #'(4.25 4.25 4.25)
    \override Stem.details.beamed-minimum-free-lengths = #'(2.8 2.5 2.25)
    \override Stem.details.beamed-extreme-minimum-free-lengths = #'(2.8 2.25)
    \override Stem.details.lengths = #'(4.25 4.25 4.25 5.0 5.75 6.75 7.75 8.75 9.75)
    \override Stem.details.stem-shorten = #'(0) }
}
