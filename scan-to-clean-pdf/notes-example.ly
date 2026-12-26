\version "2.25.12"
% Образец листа: скопировать и заменить ноты. Сборка: python3 notes.py лист.ly -o "Название (оцифровка)"
#(set-global-staff-size 20)   % выбрать под оригинал, до \include
\include "notes.ily"
\header { pdftitle = "Приклад" }
\paper { left-margin = 18\mm right-margin = 16\mm ragged-bottom = ##t }   % для целой страницы ragged-bottom убрать

up = {
  \voiceOne
  \tempo \markup \bold "Moderato"
  <e''\fu "0">8[^\rr "a" g'^\rr "i" b'^\rr "m" g'^\rr "i"] <fis''\fu "2">4 <g''\fu "3">\pos "III" |   % 1
  d''8\rest <a'\fu "1">[\lad "II" <cis''\fu "1"> <e''\fu "1">]\stopTextSpan d''4 b' |   % 2
  \flOn e'8[\lad "Fl. XII" b' e'' b']\stopTextSpan \flOff b'2 |   % 3
  \bar "|."
}
low = {
  \voiceTwo
  e2\mf d'4\str "4" b | a2_\rr "p" d' | e2 <b\barre #-1.6 #4.2 #-0.6 \fd "2">2 |
}

% заголовок: высота блока 14, места задаёт \translate
\markup \with-dimensions #'(0 . 0) #'(0 . 14) \fill-line { \translate #'(0 . 8) \fontsize #7 \bold "Приклад" }
\score {
  \new Staff << { \clef treble \key e \minor \time 4/4 } \new Voice \up \new Voice \low >>
  \layout { }   % поправки только для этого листа
}
