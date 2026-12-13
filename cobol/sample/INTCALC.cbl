      *================================================================*
      * INTCALC.cbl - Synthetic Month-End Interest & Fee Module        *
      * License: MIT                                                   *
      * Project: LegacyLens AI (CODERED '26 - Niveus Solutions Track)   *
      * Purpose: Demonstrates 8 financial business-rule branches and   *
      *          fixed-point ROUNDED vs. truncated COBOL arithmetic.   *
      *================================================================*
       IDENTIFICATION DIVISION.
       PROGRAM-ID. INTCALC.

       ENVIRONMENT DIVISION.
       CONFIGURATION SECTION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT SYSIN-FILE ASSIGN TO KEYBOARD
               ORGANIZATION IS LINE SEQUENTIAL.

       DATA DIVISION.
       FILE SECTION.
       FD  SYSIN-FILE.
       01  SYSIN-RECORD           PIC X(128).

       WORKING-STORAGE SECTION.
       01  WS-EOF-FLAG            PIC X VALUE 'N'.
           88  END-OF-INPUT             VALUE 'Y'.
       01  WS-REC-COUNT           PIC 9(4) VALUE 0.
       01  WS-INPUT-LINE          PIC X(128) VALUE SPACES.

       01  WS-RAW-FIELDS.
           05  WS-RAW-ACCT        PIC X(8)  VALUE SPACES.
           05  WS-RAW-PRIN        PIC X(24) VALUE SPACES.
           05  WS-RAW-DAYS        PIC X(12) VALUE SPACES.
           05  WS-RAW-TIER        PIC X(8)  VALUE SPACES.
           05  WS-RAW-TX          PIC X(12) VALUE SPACES.

       01  WS-INPUTS.
           05  WS-ACCT-TYPE       PIC X(1) VALUE SPACE.
           05  WS-TIER-CODE       PIC X(1) VALUE SPACE.
           05  WS-PRINCIPAL       PIC S9(9)V99 VALUE 0.
           05  WS-DAYS            PIC S9(5)    VALUE 0.
           05  WS-TX-COUNT        PIC S9(5)    VALUE 0.

       01  WS-CALC-FIELDS.
           05  WS-STATUS          PIC X(12) VALUE SPACES.
           05  WS-BRANCHES        PIC X(48) VALUE SPACES.
           05  WS-RATE            PIC 9V9(4) VALUE 0.
           05  WS-DAILY-BAL       PIC S9(9)V99 VALUE 0.
           05  WS-INTEREST        PIC S9(9)V99 VALUE 0.
           05  WS-MAINT-FEE       PIC 9(7)V99  VALUE 0.
           05  WS-ACT-FEE         PIC 9(7)V99  VALUE 0.
           05  WS-TOTAL-FEE       PIC 9(7)V99  VALUE 0.
           05  WS-BONUS           PIC 9(7)V99  VALUE 0.
           05  WS-NET-ADJ         PIC S9(9)V99 VALUE 0.
           05  WS-CLOSING-BAL     PIC S9(9)V99 VALUE 0.
           05  WS-FREE-TX-LIMIT   PIC 9(3)     VALUE 6.
           05  WS-EXCESS-TX       PIC 9(5)     VALUE 0.
           05  WS-ELIGIBLE-INT    PIC X        VALUE 'N'.

       01  WS-DISPLAY-FIELDS.
           05  WS-DSP-REC         PIC 9(3) VALUE 0.
           05  WS-DSP-PRIN        PIC -(9)9.99.
           05  WS-DSP-DAYS        PIC -(4)9.
           05  WS-DSP-RATE        PIC 0.9(4).
           05  WS-DSP-DAILY       PIC -(9)9.99.
           05  WS-DSP-INT         PIC -(9)9.99.
           05  WS-DSP-FEE         PIC -(7)9.99.
           05  WS-DSP-BONUS       PIC -(7)9.99.
           05  WS-DSP-NET         PIC -(9)9.99.
           05  WS-DSP-CLOSE       PIC -(9)9.99.

       PROCEDURE DIVISION.
       0000-MAIN.
           OPEN INPUT SYSIN-FILE
           PERFORM UNTIL END-OF-INPUT
               MOVE SPACES TO WS-INPUT-LINE
               READ SYSIN-FILE INTO WS-INPUT-LINE
                   AT END
                       SET END-OF-INPUT TO TRUE
                   NOT AT END
                       IF WS-INPUT-LINE NOT = SPACES
                          AND WS-INPUT-LINE(1:1) NOT = '#'
                           PERFORM 1000-PROCESS-RECORD
                       END-IF
               END-READ
           END-PERFORM
           CLOSE SYSIN-FILE
           STOP RUN.

       1000-PROCESS-RECORD.
           ADD 1 TO WS-REC-COUNT
           PERFORM 1100-RESET-WORK-FIELDS
           PERFORM 1200-PARSE-AND-VALIDATE

           IF WS-STATUS = 'ELIGIBLE'
              OR WS-STATUS = 'BELOW-MIN'
              OR WS-STATUS = 'ZERO-BAL'
              OR WS-STATUS = 'OVERDRAWN'
               PERFORM 2000-CALC-INTEREST-BRANCHES
               PERFORM 3000-CALC-FEE-BRANCHES
               PERFORM 4000-CALC-BONUS-AND-NET
           END-IF

           PERFORM 9000-EMIT-RECORD.

       1100-RESET-WORK-FIELDS.
           MOVE SPACES TO WS-RAW-FIELDS
           MOVE SPACE  TO WS-ACCT-TYPE WS-TIER-CODE
           MOVE 0      TO WS-PRINCIPAL WS-DAYS WS-TX-COUNT
           MOVE SPACES TO WS-STATUS WS-BRANCHES
           MOVE 0      TO WS-RATE WS-DAILY-BAL WS-INTEREST
                          WS-MAINT-FEE WS-ACT-FEE WS-TOTAL-FEE
                          WS-BONUS WS-NET-ADJ WS-CLOSING-BAL
                          WS-EXCESS-TX
           MOVE 6      TO WS-FREE-TX-LIMIT
           MOVE 'N'    TO WS-ELIGIBLE-INT.

       1200-PARSE-AND-VALIDATE.
      *    BR-01: Account, Period & Balance Validation Guard
           UNSTRING WS-INPUT-LINE DELIMITED BY ALL SPACES
               INTO WS-RAW-ACCT
                    WS-RAW-PRIN
                    WS-RAW-DAYS
                    WS-RAW-TIER
                    WS-RAW-TX
           END-UNSTRING

           MOVE FUNCTION UPPER-CASE(WS-RAW-ACCT(1:1))
             TO WS-ACCT-TYPE
           MOVE FUNCTION UPPER-CASE(WS-RAW-TIER(1:1))
             TO WS-TIER-CODE
           IF WS-TIER-CODE NOT = 'P'
               MOVE 'S' TO WS-TIER-CODE
           END-IF

           IF WS-ACCT-TYPE NOT = 'S' AND WS-ACCT-TYPE NOT = 'C'
               MOVE 'ERR-ACCT' TO WS-STATUS
               MOVE 'BR-01'    TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           IF FUNCTION TEST-NUMVAL(WS-RAW-PRIN) NOT = 0
              OR FUNCTION TEST-NUMVAL(WS-RAW-DAYS) NOT = 0
              OR FUNCTION TEST-NUMVAL(WS-RAW-TX) NOT = 0
               MOVE 'ERR-INPUT' TO WS-STATUS
               MOVE 'BR-01'     TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           COMPUTE WS-PRINCIPAL = FUNCTION NUMVAL(WS-RAW-PRIN)
           COMPUTE WS-DAYS      = FUNCTION NUMVAL(WS-RAW-DAYS)
           COMPUTE WS-TX-COUNT  = FUNCTION NUMVAL(WS-RAW-TX)

           IF WS-DAYS < 1 OR WS-DAYS > 366
               MOVE 'ERR-DAYS' TO WS-STATUS
               MOVE 'BR-01'    TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           IF WS-TX-COUNT < 0
               MOVE 'ERR-TX'   TO WS-STATUS
               MOVE 'BR-01'    TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           IF WS-PRINCIPAL < 0
               MOVE 'OVERDRAWN' TO WS-STATUS
               MOVE 'BR-01'     TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           IF WS-PRINCIPAL = 0
               MOVE 'ZERO-BAL'  TO WS-STATUS
               MOVE 'BR-01'     TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

      *    BR-02: Minimum Balance Eligibility Condition
           IF WS-ACCT-TYPE = 'S' AND WS-PRINCIPAL < 100.00
               MOVE 'BELOW-MIN'   TO WS-STATUS
               MOVE 'BR-01,BR-02' TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           IF WS-ACCT-TYPE = 'C' AND WS-PRINCIPAL < 500.00
               MOVE 'BELOW-MIN'   TO WS-STATUS
               MOVE 'BR-01,BR-02' TO WS-BRANCHES
               EXIT PARAGRAPH
           END-IF

           MOVE 'ELIGIBLE'    TO WS-STATUS
           MOVE 'Y'           TO WS-ELIGIBLE-INT
           MOVE 'BR-01,BR-02' TO WS-BRANCHES.

       2000-CALC-INTEREST-BRANCHES.
           IF WS-ELIGIBLE-INT NOT = 'Y'
               IF WS-PRINCIPAL > 0
                   COMPUTE WS-DAILY-BAL ROUNDED =
                       (WS-PRINCIPAL * WS-DAYS) / 365
               END-IF
               EXIT PARAGRAPH
           END-IF

      *    BR-05: Prorated Daily Balance Calculation
           COMPUTE WS-DAILY-BAL ROUNDED =
               (WS-PRINCIPAL * WS-DAYS) / 365

           IF WS-ACCT-TYPE = 'S'
      *        BR-03: Savings Tiered Rate Selection
               IF WS-PRINCIPAL >= 5000.00 OR WS-TIER-CODE = 'P'
                   MOVE 0.0475 TO WS-RATE
               ELSE
                   MOVE 0.0425 TO WS-RATE
               END-IF
      *        BR-05: Savings Interest (ROUNDED half-away-from-zero)
               COMPUTE WS-INTEREST ROUNDED =
                   (WS-PRINCIPAL * WS-RATE * WS-DAYS) / 365
               STRING FUNCTION TRIM(WS-BRANCHES)
                      ',BR-03,BR-05(ROUNDED)'
                      DELIMITED BY SIZE INTO WS-BRANCHES
               END-STRING
           ELSE
      *        BR-04: Checking Tiered Rate Selection
               IF WS-PRINCIPAL >= 25000.00 OR WS-TIER-CODE = 'P'
                   MOVE 0.0175 TO WS-RATE
               ELSE
                   MOVE 0.0100 TO WS-RATE
               END-IF
      *        BR-05: Checking Interest (No ROUNDED -> Truncated)
               COMPUTE WS-INTEREST =
                   (WS-PRINCIPAL * WS-RATE * WS-DAYS) / 365
               STRING FUNCTION TRIM(WS-BRANCHES)
                      ',BR-04,BR-05(TRUNC)'
                      DELIMITED BY SIZE INTO WS-BRANCHES
               END-STRING
           END-IF.

       3000-CALC-FEE-BRANCHES.
      *    BR-06: Monthly Maintenance & Overdraft Fee Calculation
           IF WS-ACCT-TYPE = 'S'
               IF WS-PRINCIPAL < 0
                   MOVE 25.00 TO WS-MAINT-FEE
               ELSE
                   IF WS-PRINCIPAL < 500.00 AND WS-TIER-CODE NOT = 'P'
                       MOVE 5.00 TO WS-MAINT-FEE
                   END-IF
               END-IF
           ELSE
               IF WS-PRINCIPAL < 0
                   MOVE 35.00 TO WS-MAINT-FEE
               ELSE
                   IF WS-PRINCIPAL < 1500.00 AND WS-TIER-CODE NOT = 'P'
                       MOVE 12.00 TO WS-MAINT-FEE
                   END-IF
               END-IF
           END-IF

           IF WS-MAINT-FEE > 0
               STRING FUNCTION TRIM(WS-BRANCHES) ',BR-06'
                      DELIMITED BY SIZE INTO WS-BRANCHES
               END-STRING
           END-IF

      *    BR-07: Excess Activity Fee & Premier Waiver
           IF WS-TIER-CODE = 'P'
               MOVE 12 TO WS-FREE-TX-LIMIT
           ELSE
               MOVE 6  TO WS-FREE-TX-LIMIT
           END-IF

           IF WS-TX-COUNT > WS-FREE-TX-LIMIT
               COMPUTE WS-EXCESS-TX = WS-TX-COUNT - WS-FREE-TX-LIMIT
               IF WS-ACCT-TYPE = 'S'
                   COMPUTE WS-ACT-FEE = WS-EXCESS-TX * 3.00
               ELSE
                   COMPUTE WS-ACT-FEE = WS-EXCESS-TX * 1.50
               END-IF
               STRING FUNCTION TRIM(WS-BRANCHES) ',BR-07'
                      DELIMITED BY SIZE INTO WS-BRANCHES
               END-STRING
           END-IF

           COMPUTE WS-TOTAL-FEE = WS-MAINT-FEE + WS-ACT-FEE.

       4000-CALC-BONUS-AND-NET.
      *    BR-08: Premier Retention Bonus & Net Closing Balance
           IF WS-ELIGIBLE-INT = 'Y'
              AND WS-TIER-CODE = 'P'
              AND WS-PRINCIPAL >= 10000.00
              AND WS-DAYS >= 90
               IF WS-ACCT-TYPE = 'S'
                   COMPUTE WS-BONUS ROUNDED =
                       (WS-PRINCIPAL * 0.0025 * WS-DAYS) / 365
               ELSE
                   COMPUTE WS-BONUS =
                       (WS-PRINCIPAL * 0.0025 * WS-DAYS) / 365
               END-IF
               STRING FUNCTION TRIM(WS-BRANCHES) ',BR-08'
                      DELIMITED BY SIZE INTO WS-BRANCHES
               END-STRING
           END-IF

           COMPUTE WS-NET-ADJ =
               WS-INTEREST + WS-BONUS - WS-TOTAL-FEE
           COMPUTE WS-CLOSING-BAL =
               WS-PRINCIPAL + WS-NET-ADJ.

       9000-EMIT-RECORD.
           MOVE WS-REC-COUNT  TO WS-DSP-REC
           MOVE WS-PRINCIPAL  TO WS-DSP-PRIN
           MOVE WS-DAYS       TO WS-DSP-DAYS
           MOVE WS-RATE       TO WS-DSP-RATE
           MOVE WS-DAILY-BAL  TO WS-DSP-DAILY
           MOVE WS-INTEREST   TO WS-DSP-INT
           MOVE WS-TOTAL-FEE  TO WS-DSP-FEE
           MOVE WS-BONUS      TO WS-DSP-BONUS
           MOVE WS-NET-ADJ    TO WS-DSP-NET
           MOVE WS-CLOSING-BAL TO WS-DSP-CLOSE

           DISPLAY
               'REC='      WS-DSP-REC
               '|TYPE='    WS-ACCT-TYPE
               '|TIER='    WS-TIER-CODE
               '|STATUS='  FUNCTION TRIM(WS-STATUS)
               '|PRIN='    FUNCTION TRIM(WS-DSP-PRIN)
               '|DAYS='    FUNCTION TRIM(WS-DSP-DAYS)
               '|RATE='    WS-DSP-RATE
               '|DAILY='   FUNCTION TRIM(WS-DSP-DAILY)
               '|INT='     FUNCTION TRIM(WS-DSP-INT)
               '|FEE='     FUNCTION TRIM(WS-DSP-FEE)
               '|BONUS='   FUNCTION TRIM(WS-DSP-BONUS)
               '|NET='     FUNCTION TRIM(WS-DSP-NET)
               '|CLOSE='   FUNCTION TRIM(WS-DSP-CLOSE)
               '|RULES='   FUNCTION TRIM(WS-BRANCHES)
           END-DISPLAY.
