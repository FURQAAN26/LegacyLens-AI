      *================================================================*
      * PAYROLL.cbl - Synthetic Biweekly Payroll & Tax Withholding     *
      * License: MIT                                                   *
      * Project: LegacyLens AI (CODERED '26 - Niveus Solutions Track)   *
      * Purpose: Demonstrates overtime multipliers, tiered tax,        *
      *          FICA ROUNDED vs truncated net pay in COBOL.           *
      * Input:   <EMP_ID> <HOURS> <HOURLY_RATE> <EXEMPT_STATUS>        *
      *================================================================*
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PAYROLL.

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
           05  WS-RAW-EMP         PIC X(12) VALUE SPACES.
           05  WS-RAW-HOURS       PIC X(12) VALUE SPACES.
           05  WS-RAW-RATE        PIC X(12) VALUE SPACES.
           05  WS-RAW-EXEMPT      PIC X(8)  VALUE SPACES.

       01  WS-WORK.
           05  WS-EMP-ID          PIC X(10) VALUE SPACES.
           05  WS-HOURS           PIC S9(5)V99 VALUE 0.
           05  WS-HOURLY-RATE     PIC S9(5)V99 VALUE 0.
           05  WS-EXEMPT          PIC X(1) VALUE 'N'.
           05  WS-STATUS          PIC X(12) VALUE SPACES.
           05  WS-REG-HOURS       PIC 9(5)V99 VALUE 0.
           05  WS-OT-HOURS        PIC 9(5)V99 VALUE 0.
           05  WS-GROSS-PAY       PIC 9(7)V99 VALUE 0.
           05  WS-TAX-RATE        PIC 9V9(4)  VALUE 0.
           05  WS-FED-TAX         PIC 9(7)V99 VALUE 0.
           05  WS-FICA            PIC 9(7)V99 VALUE 0.
           05  WS-NET-PAY         PIC 9(7)V99 VALUE 0.

       01  WS-DSP.
           05  WS-DSP-REC         PIC 9(3) VALUE 0.
           05  WS-DSP-HRS         PIC -(4)9.99.
           05  WS-DSP-RATE        PIC -(4)9.99.
           05  WS-DSP-GROSS       PIC -(6)9.99.
           05  WS-DSP-TAX         PIC -(6)9.99.
           05  WS-DSP-FICA        PIC -(6)9.99.
           05  WS-DSP-NET         PIC -(6)9.99.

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
                           PERFORM 1000-PROCESS-EMP
                       END-IF
               END-READ
           END-PERFORM
           CLOSE SYSIN-FILE
           STOP RUN.

       1000-PROCESS-EMP.
           ADD 1 TO WS-REC-COUNT
           MOVE SPACES TO WS-RAW-FIELDS WS-EMP-ID WS-STATUS
           MOVE 0 TO WS-HOURS WS-HOURLY-RATE WS-REG-HOURS
                     WS-OT-HOURS WS-GROSS-PAY WS-TAX-RATE
                     WS-FED-TAX WS-FICA WS-NET-PAY

           UNSTRING WS-INPUT-LINE DELIMITED BY ALL SPACES
               INTO WS-RAW-EMP
                    WS-RAW-HOURS
                    WS-RAW-RATE
                    WS-RAW-EXEMPT
           END-UNSTRING

           MOVE WS-RAW-EMP(1:10) TO WS-EMP-ID
           MOVE FUNCTION UPPER-CASE(WS-RAW-EXEMPT(1:1)) TO WS-EXEMPT
           IF WS-EXEMPT NOT = 'Y'
               MOVE 'N' TO WS-EXEMPT
           END-IF

           IF FUNCTION TEST-NUMVAL(WS-RAW-HOURS) NOT = 0
              OR FUNCTION TEST-NUMVAL(WS-RAW-RATE) NOT = 0
               MOVE 'ERR-INPUT' TO WS-STATUS
               PERFORM 9000-EMIT-PAY
               EXIT PARAGRAPH
           END-IF

           COMPUTE WS-HOURS = FUNCTION NUMVAL(WS-RAW-HOURS)
           COMPUTE WS-HOURLY-RATE = FUNCTION NUMVAL(WS-RAW-RATE)

           IF WS-HOURS < 0 OR WS-HOURLY-RATE <= 0
               MOVE 'ERR-RANGE' TO WS-STATUS
               PERFORM 9000-EMIT-PAY
               EXIT PARAGRAPH
           END-IF

           MOVE 'PAID' TO WS-STATUS
           IF WS-HOURS > 80.00 AND WS-EXEMPT = 'N'
               MOVE 80.00 TO WS-REG-HOURS
               COMPUTE WS-OT-HOURS = WS-HOURS - 80.00
               COMPUTE WS-GROSS-PAY ROUNDED =
                   (WS-REG-HOURS * WS-HOURLY-RATE) +
                   (WS-OT-HOURS * WS-HOURLY-RATE * 1.5)
           ELSE
               MOVE WS-HOURS TO WS-REG-HOURS
               COMPUTE WS-GROSS-PAY ROUNDED =
                   WS-HOURS * WS-HOURLY-RATE
           END-IF

           IF WS-GROSS-PAY >= 4000.00
               MOVE 0.2200 TO WS-TAX-RATE
           ELSE
               IF WS-GROSS-PAY >= 1500.00
                   MOVE 0.1500 TO WS-TAX-RATE
               ELSE
                   MOVE 0.1000 TO WS-TAX-RATE
               END-IF
           END-IF

      *    Fed tax truncated; FICA (7.65%) ROUNDED half-away-from-zero
           COMPUTE WS-FED-TAX = WS-GROSS-PAY * WS-TAX-RATE
           COMPUTE WS-FICA ROUNDED = WS-GROSS-PAY * 0.0765
           COMPUTE WS-NET-PAY = WS-GROSS-PAY - WS-FED-TAX - WS-FICA

           PERFORM 9000-EMIT-PAY.

       9000-EMIT-PAY.
           MOVE WS-REC-COUNT   TO WS-DSP-REC
           MOVE WS-HOURS       TO WS-DSP-HRS
           MOVE WS-HOURLY-RATE TO WS-DSP-RATE
           MOVE WS-GROSS-PAY   TO WS-DSP-GROSS
           MOVE WS-FED-TAX     TO WS-DSP-TAX
           MOVE WS-FICA        TO WS-DSP-FICA
           MOVE WS-NET-PAY     TO WS-DSP-NET

           DISPLAY
               'REC='    WS-DSP-REC
               '|EMP='   FUNCTION TRIM(WS-EMP-ID)
               '|STATUS=' FUNCTION TRIM(WS-STATUS)
               '|HRS='   FUNCTION TRIM(WS-DSP-HRS)
               '|RATE='  FUNCTION TRIM(WS-DSP-RATE)
               '|GROSS=' FUNCTION TRIM(WS-DSP-GROSS)
               '|TAX='   FUNCTION TRIM(WS-DSP-TAX)
               '|FICA='  FUNCTION TRIM(WS-DSP-FICA)
               '|NET='   FUNCTION TRIM(WS-DSP-NET)
           END-DISPLAY.
